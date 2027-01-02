# The Sushi IR: SHIR and SLIR

This document is the design of the two intermediate representations of the compiler: SHIR,
the Sushi High-level IR, and SLIR, the Sushi Low-level IR. It tells what the two IRs are, why
they have this shape, and the rules that hold them. The reference of the code is [the SHIR
reference](../internals/shir.md) and [the SLIR reference](../internals/slir.md).

The pipeline is `AST -> SHIR -> SLIR -> LLVM IR`. The backend emits each function from SLIR,
and no backend module reads the AST. In a program with no error, a construct that a stage
does not handle is an internal error (CE0000).

## The decisions, in one place

- Two levels: `AST -> SHIR -> SLIR -> LLVM`. The AST stays (sections 5 and 6).
- The AST keeps the smallest possible interface: four questions, three gates (section 6).
- `scope` STAYS on the AST, and it has one more output: the binding table. Three passes run
  on SHIR (7.1).
- `effects` STAYS on the AST. It runs whole-program, before any SHIR exists (7.1).
- Every answer that `typecheck` gives lives in `TypeckResults`. A SHIR node never gets a field
  that a pass fills in later (7.3).
- One fact, one writer. A fact that `typecheck` and `borrow` can both decide belongs to
  `borrow`, in `OwnershipResults` (7.9).
- Calling conventions from Swift SIL. The modes of Sushi map one-for-one (8.1).
- Value model from Rust MIR: places and locals, NOT SSA (8.1).
- No unwinding machinery. `Call` is a STATEMENT, not a terminator (8.1).
- **SHIR is MONOMORPHIC.** The template check is one more body, at opaque type arguments
  (9.1).
- The copy fixpoint STAYS (9.2).
- SHIR and SLIR are TWO hierarchies, not one node set with levels (9.3).
- `.slib` does not change (9.4).
- Constants are declaration-level, evaluated on the AST (9.5).
- A printer yes, a parser no: `--dump-shir` and `--dump-slir` (9.6).
- The per-type emitter families stay. SLIR calls them with operands, never with an AST node.
  A family moves into SLIR only when a named optimization needs it, by its own decision
  (9.7).
- `lift` rewrites nothing and writes `LiftResults`. `Lambda` stays in SHIR through `borrow`;
  SLIR lowering cuts the function and builds the closure (7.9, 9.8).
- Every SLIR statement and terminator carries a `Span`. The verifier refuses one without
  (8.2, 8.13).

---

## 1. Why two IRs

The AST does one job well: it records what the user wrote, with the source spans that a
diagnostic needs. A compiler whose backend reads the AST gives it two more jobs: the AST
becomes the substrate of the semantic passes, and the input to code generation. That shape
works until the language has ownership. Sushi has ownership.

When the AST is the only representation, the facts of the analysis go onto the nodes as
fields, and the backend reads them back. That is an intermediate representation grown in
place: a field per fact, spread across node classes, with no owner and no completeness
check. Three faults follow from that shape. One fact can have two writers, so no pass can say
that the field is final. A set of fields that must be one set differs from one node class to
the next. And the backend can write a fact too. A missing fact is then an internal error at
emit time, in a design that passes notes.

The same shape makes the ownership rule run two times: one time in the `borrow` pass to check
it, and again in the backend, while it emits, to act on it. The state of the moves and of the
drop flags is then kept on LLVM objects, on name strings and on the identity of AST nodes.
The backend also makes semantic decisions by a match on the syntax: it finds the walk of a
`foreach`, the kind of a callee or the concat peephole again from the shape of the source,
and it calls a semantic type inference while it emits. Each surface form of the syntax
(`Call`, `MethodCall` and `DotCall`; `Let` and `Rebind`; three array forms) is backend code of
its own, and a spelling with more than one meaning (4.8) makes the backend find the meaning
again.

The two IRs remove each of these faults. SHIR gives the body passes a tree in which each node
has one meaning, and typed side tables with one writer each hold their answers (7.3, 7.9).
SLIR gives the backend a control-flow graph in which each ownership decision is an
instruction: `Copy` and `Move` operands, `Drop`, `DropIfSet` and borrow regions (section 8).
The pass that proved a decision writes it down, and nothing works it out a second time.

---

## 2. Goals

**One place where a fact is decided, and one place where it is read.**
A pass decides a semantic fact and records it as data. No consumer derives it again.

**Typed side tables, not analysis fields on nodes.**
A field per fact, spread across node classes with no owner and no completeness check
(section 1), becomes owned, completeness-checked tables with one writer each. See 7.3 and
7.9. This is a real change, not a rename.

**Explicit ownership.**
`move`, `copy`, `borrow`, `clone` and `drop` are instructions that lowering writes from the
answers of the `borrow` pass, not decisions that the code generator takes.

**A compiler that is testable below end-to-end.**
Assert that a source shape lowers to an expected instruction sequence, with no `cc` (9.6).

**A smaller backend.**
Collapse surface forms so that one lowering serves many syntaxes.

**Optimizations that LLVM cannot see.**
Clone elision, drop-flag removal, perk devirtualization, bounds-check removal. These need
facts that are gone before LLVM receives the module. SLIR is the place for a range analysis:
a CFG with typed locals, explicit `Len` and explicit bounds checks.

**The quality of the diagnostics.**
No diagnostic may lose its location or its wording.

**The smallest possible interface of the AST, and only its own job.**
The AST is a record of syntax. Section 6 is the rule, and gates hold it.

**One source of locations for the emitted code.**
Every SLIR statement and terminator carries a `Span`, and the verifier refuses one without
(8.13). Debug information (`-g`, DWARF) then reads one field at one emission site, not a
location threaded through each emitter.

## 3. Non-goals

**A second backend.** LLVM stays. SLIR makes a second backend possible. That is a side effect
and not a reason.

**Deleting the AST.** The AST keeps syntax and source spans. The `ast_builder` does not
change. When somebody proposes to finish the job, the answer is section 6.

**Faster compilation.** An IR is a place to put optimizations. It is not itself one.

**New language features.** The IRs change how the compiler works, not what the language
means.

**Changing the pass order.** The names and the order in the `SemanticAnalyzer.check()`
docstring stay.

**Fixing the generic inference gaps.** The inference gaps of the generic call (a
bare-parameter lambda, a type parameter that only the return type names, no explicit `@(...)`
on a method call) are not a part of this design.

**Rewriting the runtime emitters.** The per-type emitter families (9.7) keep their job. They
take no AST input, and that is the one change.

---

## 4. Language facts that fix the design

Each fact below is a property of Sushi, not of the implementation. Each one settles a
design choice, and each was verified in the tree.

### 4.1 Parameter modes are CONVENTIONS, not types

This decides which IR to model on. Sushi declares a mode at both ends of a call
([CE2427](../error-catalog.md#ce2427)). Swift SIL declares conventions. Rust derives
everything from the type and has no convention concept at all.

| Sushi | Swift SIL | Rust |
|---|---|---|
| `string x` (the default borrow) | `@guaranteed` | follows from `&T` |
| `nom string x` | `@owned` | follows from `T` by value |
| `peek string x` | `@in_guaranteed` | follows from `&T` |
| `poke string x` | `@inout` | follows from `&mut T` |

Four for four. **On the ownership axis, SIL is the closer model** (8.1). MIR offers
Sushi nothing here, because Rust never needed the concept.

### 4.2 Sushi does not unwind

`emit_runtime_error` and `emit_runtime_error_with_values` (`backend/runtime/errors.py`),
and the emitter of a SLIR `Trap` (`backend/slir/emit.py`), write to stderr and call
`exit(1)`. There are no exceptions; an error is a `Result` value, and a trap stops the
program. The backend emits no `invoke` and no `landingpad`.

A large part of Rust MIR's weight comes from unwinding. Every `Call` terminator carries an
unwind successor, cleanup blocks exist for the unwind path, and drop elaboration must be
correct on both paths.

Sushi needs none of it. This is a permanent simplification and it belongs to the language,
not to the implementation. See 8.1.

### 4.3 A template is checked as one more body, at opaque type arguments

A generic body is checked where it is written (`checked-generics.md`). Each type parameter
is OPAQUE, and an operation on it is legal only when a constraint promises it: `Eq` gives
`==`, `Ord` gives `<`, `Clone` gives `.clone()`, and arithmetic on `T` is refused.

The mechanism is one more BODY. `passes/types/templates.py` makes a header of the template,
with each type parameter replaced by its opaque form and with no body, inside an overlay of
the program tables. `typecheck` checks that header and walks the SHIR body of the template
as written, whose origin is `TemplateCheck`; each type that the body writes is read at the
opaque parameters (`TemplateValidator.written_type`). `lift` and `borrow` read that body in
the overlay. No pass copies or stamps the body of a template. The written template is
then skipped by the ordinary passes.

The real instances are still cut by `monomorphize` and still checked one by one, but each
one reports only the PER-INSTANCE REMAINDER (`checked-generics.md` §8.2): consume or copy
of an owning value, the drop set and the order of `drop()`, the derived methods of the
concrete type, the layout, E3 ([CE2084](../error-catalog.md#ce2084)), an owning lambda
parameter ([CE2094](../error-catalog.md#ce2094)), and what a call destroys when only the copy
knows its target ([CE2406](../error-catalog.md#ce2406), [CE2450](../error-catalog.md#ce2450)).
Any other error from an instance is [CE0149](../error-catalog.md#ce0149): a fault that the
template check missed. A type argument that holds a reference in a field (`Box@(peek i32)`) is
no [CE2419](../error-catalog.md#ce2419), in the template check and in each copy. The template
check runs also when the copies of the function grow without end, so its faults come beside
[CE0151](../error-catalog.md#ce0151).

So the CHECK is per template, and every fact that code generation needs is per instance.
This settles 9.1: SHIR is built per body, and the template check is one more body.

### 4.4 An iterator is a value, and the walk is chosen statically

An `Iterator@(T)` is a value (`iteration.md`, ruling 10). It has the shape of a closure,
`{next_fn, state, drop_fn, clone_fn}`, and each source (a contiguous cursor, each HashMap
view, a range, `Iterator.new`, each lazy adapter) supplies its own three functions.

The loop kind is still chosen statically. `typecheck` decides it once
(`check_iterator_walk`, `passes/types/visit/walks.py`): a range or a built-in producer written as
the iterable is a DIRECT walk with no call through `next_fn` and no allocation, a type with
`next()` is a protocol walk, and every other iterator is a walk of a value through its
`next_fn`. `LoopKind` (7.7) has a variant for each.

Two facts about the iterator belong to `borrow`, not to `typecheck`: whether a producer
over a place makes a LENT iterator (a stack state) or an OWNED one (a heap state), and
whether a lent iterator leaves its function through a `peek` return and so moves its state
to the heap. Whether a `foreach` walks its value in place, through a `poke` root, is a
borrow fact too. All three are in `OwnershipResults` (7.9).

A `let` that holds a lent iterator owns its value and borrows the owners of its source. A
`let` of such a `let` (`let b = a`) MOVES it: `b` holds the value and the
owners, a later use of `a` is [CE2405](../error-catalog.md#ce2405), and a `peek` return of `b`
follows `b` to the producer, whose state goes to the heap. No two locals hold one state.

### 4.5 `expand` dies in `monomorphize`, except in the template check

`monomorphize/unroll.py` rewrites every `Expand` of an instance into ordinary statements.
The collect pass refuses an `expand` in a position that has no pack
([CE0119](../error-catalog.md#ce0119)).

The body of the template check of 4.3 keeps its `Expand`: `typecheck` checks the body once,
for every pack element. An `Expand` anywhere else is an internal error
([CE0015](../error-catalog.md#ce0015)). So SHIR has an `Expand` node, legal only in a
template check body. A template check body lowers to SLIR as a check-only function (8.2),
and there an `Expand` is a body that runs zero or more times: a `Choice` (8.8).

Each `Expand` binds its own opaque element type (`PackElements`), which has the constraints
of the pack. The value pack is no value: a parameter with `pack` has no type row, and a read
of it, also as a bloom, is [CE0144](../error-catalog.md#ce0144) at the name. `borrow` checks
the body of an `Expand` as a loop body, to its fixed point, because it runs zero or more
times, so a move of an outer value in it is a move in a loop. It is no loop of its own: a
`break` and a `continue` in it go to the frames of the enclosing loop. The binder is a borrow
of the value of the caller, so a consuming use of it is
[CE2411](../error-catalog.md#ce2411). In an instance, no path reaches a statement after a copy
that ends every path, or after a statement whose arms end every path because of a copy in
one of them (`reached_statements`, 7.2).

### 4.6 A rebind frees the OLD value, in a fixed order

`rebind` (`semantics/slir/lower_rebind.py`) reads the new value FIRST, then drops the old
value, then stores. The
order is normative: the source may alias the value about to be freed, so any other order
double-frees a string or leaks an array. Drop placement carries this as rule 6 of 8.10.

### 4.7 A constant is read while its unit's AST is built

`ConstantEvaluator` is called from `ast_builder/builder.py`, because a fixed array's size
is read while that unit's AST is built. That path is AST-level by language design and
cannot move. This settles 9.5: constants are a declaration-level concern, and no IR level
ever evaluates one.

### 4.8 One spelling, several meanings, chosen by position

| Spelling | Meanings | Who decides |
|---|---|---|
| `a..b` | a run in an array literal; a loop bound; a slice index; an `Iterator@(i32)` value | the syntax for the run and the slice; `typecheck` for the loop bound against the value |
| `x.y` | a field; a tuple element (`.0`); another unit's storage or constant (`ns.v`) | the binding table for a namespace; the syntax for a tuple element |
| `x[i]` | an element; a slice (`x[a..b]`) | the syntax |
| `e as T` | a numeric cast; an error conversion (`extend A as B:`) | `typecheck` |

Lowering splits what the syntax and the binding table already decide (`Slice`, `ArrayRun`,
`StorageRef`). What only `typecheck` knows stays one SHIR node, and the answer goes into
`TypeckResults`.

### 4.9 `dont_panic` is a fact about what the user wrote

The header marker `dont_panic because "..."` makes the AST builder set
`IndexAccess.unchecked` on every non-slice index in the body, and it stops at a lambda
(`semantics/unchecked_index.py`). The flag derives from the source alone. So it is a
legal field of the SHIR `Index` node, and SLIR lowering reads it to omit the bounds check.
A slice keeps its range check ([RE2028](../error-catalog.md#re2028)) in every body.

---

## 5. The end state

```
source
  |
  v
 AST  ......... syntax and source spans. Declarations. NOTHING ELSE.  (section 6)
  |             `monomorphize` is the ONE pass that rewrites it.
  |
  |  lower (bodies only, per copy: an instance, or a template check body)
  v
 SHIR  ......... typed, names resolved, calls resolved, MONOMORPHIC.   (section 7)
  |             `typecheck`, `lift` and `borrow` run here. `scope` does NOT (7.1).
  |
  |  lower (instances only)
  v
 SLIR  ......... CFG, places, explicit ownership and conventions.      (section 8)
  |
  v
LLVM IR
```

Two rules define the shape:

- **SHIR is a tree. SLIR is a graph.** SHIR keeps nested expressions because
  `typecheck` and `borrow` want them. SLIR is basic blocks with explicit control flow.
  This structural gap is also why they are two hierarchies (9.3).
- **Both levels are monomorphic** (9.1). `monomorphize` keeps its position, ahead
  of SHIR construction, and keeps working on the AST.

---

## 6. The AST interface

**The rule: the AST is a record of what the user wrote. It answers questions about
syntax. It answers nothing else, and it carries nothing else.**

This is a goal of section 2, and the reason for the two IRs: section 1 says that the AST
is overloaded, not wrong. Take the extra jobs away and it is a good data structure again.

### 6.1 The four legitimate questions

Only these may be asked of the AST:

1. **"What did the user write here?"** Declarations, and bodies before lowering.
2. **"Where in the file is it?"** `loc: Span`, on every node, for every diagnostic.
3. **"What was next to what?"** Lexical adjacency. The `docs` pass needs this and only the
   AST can answer it: a doc block attaches to the declaration on the next line, and a
   blank line or a comment breaks the attachment ([CW7001](../error-catalog.md#cw7001)).
   No IR can answer that, at any level. This question alone makes the AST permanent.
4. **"What does this unit declare, and what does a body NAME?"** The declaration table
   that the whole-program passes from `collect` to `effects` read, and the bodies they
   walk for a name: the generic instantiations a body names (`instantiate`), the
   declarations a body reaches (`unused`), the indexes under a `dont_panic` header and
   the `Result.Ok` rule of a channel body (`collect`), the `poke` parameter a body destroys
   (`effects`). Each runs before any SHIR exists.

### 6.2 What the AST must never do again

- **Carry an analysis result.** No pass may write an analysis fact onto a node. The
  channel of section 1 is the failure this design exists to end. A marker that the AST builder sets from the source
  (`nom_marked`, `unchecked`, `borrowed_return`, `dont_panic`) is syntax and stays.
- **Be rewritten by more than one pass.** `monomorphize` is the single sanctioned
  rewriter (9.1). The template check writes nothing on the AST: it reads
  the SHIR body of the written template, and makes a header with no body. Every other pass treats
  the AST as immutable.
- **Be read by the backend.** The new backend reads SLIR and nothing else.
- **Be read by a per-body pass.** The BODY modules of `typecheck`, `lift` and `borrow`
  read SHIR only. The declaration half of `typecheck` and `borrow`
  stays on the AST (6.4). Every WHOLE-PROGRAM pass, `collect` to `effects`, reads the
  AST, bodies included: each runs before any SHIR exists, and asks question 4. `scope` is
  the one per-body pass that stays on the AST, and 7.1 says why.

### 6.3 The lowering surface

The entire interface between the AST and everything downstream is two entry points:

```
lower_body(bindings, ctx) -> ShirBody      # bodies, once scope has run
declarations(units, tables, shir, *,       # declarations, for the backend
             copies) -> DeclTable
```

`lower_body` (`semantics/shir/lowering.py`) reads the AST body from `bindings.body`.
`declarations` (`semantics/decl_table.py`) reads the units, the `SymbolTables`, the
`LoweredProgram` of SHIR, and the list of the monomorphized extensions (`copies`) that the
analyzer keeps.

Anything that needs a third entry point is a design smell and must be argued for in this
document first.

**The declaration table.** `declarations` makes ONE `DeclTable` for each program
(`semantics/decl_table.py`). `codegen_for` (`compiler/pipeline.py`) calls it at the hand-off
to the backend, after the last pass of the analysis: the copy fixpoint adds instances after
the per-unit loop, so an earlier table does not hold them. The table is frozen. The builder
reads the declarations of the AST of each unit, the symbol tables (`SymbolTables`), the SHIR
program (for the `DeclId` of each body) and the constant evaluator. The `DeclId` of a body
is the id that `DeclNames.declare` gave it in lowering (`semantics/shir/decls.py`); the
table keeps no id of a reference, which `DeclNames.refer` gives. The builder is the one
reader of a declaration of the AST after the analysis. The table is in `semantics/`, and the
backend reads it (`semantics` never imports `backend`). Its fields are the facts that the
declaration round of the backend reads, and no more:

```
DeclTable
  units           : {str: UnitDecls}   # by unit name; a unit with no AST has no row
  copies          : [MethodDecl]       # each monomorphized extension; its home unit defines it

UnitDecls
  functions    : [FunctionDecl]        # the written functions in source order, then the instances by name
  methods      : [MethodDecl]          # the extensions, then the methods of each perk implementation
  globals      : [GlobalDecl]          # each constant and each `var`, in source order
  perk_symbols : [str]                 # the symbol of each perk method
  stdlib_imports : [str]               # the stdlib module of each `use <...>`, as written, in order

FunctionDecl
  name, unit, symbol                   # `declaring_unit`, `function_symbol`
  is_public : bool
  params    : [(str, Type)]
  ret, err_type, written_channel, resolved_result   # the written signature
  body      : DeclId | None            # the key of its `SlirFunction`

MethodDecl
  name, symbol                         # the symbol of a call site: `extension_decl_symbol`
  receiver   : Type | None             # None for a static
  by_pointer : bool                    # a `peek self` or a `poke self` receiver
  params     : [(str, Type)]
  ret, err_type, written_channel       # the written signature
  home_unit  : str | None
  body       : DeclId | None

GlobalDecl
  name, unit, symbol                   # `global_symbol`; `unit` is the unit of its scope
  data_name   : str                    # the name of the bytes of a string value
  ty          : Type | None
  is_var      : bool
  empty       : bool                   # a `var` whose initializer allocates nothing
  value       : ConstantValue | None   # the folded value of the initializer (9.5)
  loc         : Span
```

Five rules hold the table:

- The builder folds the initializer of each constant and each `var` with the constant
  evaluator, as the unit of its scope reads it (9.5). The table holds the value, not the
  expression. A `var` whose initializer allocates nothing has no value: the backend gives
  it the zero value of the type.
- The table keeps a fault for the backend. A global with no type, or with no value where the
  round needs one, is an internal error of the declaration round (8.2).
- A record keeps the WRITTEN signature (`ret`, `err_type`, `written_channel`), because the
  backend has one reader of the channel (`channel_result_of`), and that reader also reads a
  signature of a library. A function record also keeps `resolved_result`, the interned
  `Result` of a spelled `Result@(T, E)` return; a method record has no such field, because
  an extension declaration has none.
- The builder resolves a type that is still an `UnknownType` with `require_named_type`
  (`semantics/type_resolution.py`): a name with no declaration is the internal error CE0020.
  The builder also resolves a parameter type that writes an instance (`Box@(i32) b`, a
  `GenericTypeRef`) to the instance that the analysis interned, with its iterator items in
  their one form (`settle_in_tables`). It writes nothing on the AST, and `typecheck` writes
  no parameter type on the AST.
- The symbols are those of the mangling seams (`function_symbol`, `extension_decl_symbol`,
  `global_symbol`, `impl_method_symbol`). The table holds each symbol, and the backend
  derives none from a declaration.

The readers: the declaration round of `codegen_llvm.py` (the functions, the methods, the
globals and the body of each), `functions/` (each prototype) and `backend/slir/bodies.py`
(the `SlirFunction` of a `body`). No backend module reads the AST.

The manifest of a library is not a reader of the table. It writes no LLVM, and it is a module
of the compiler (`compiler/library_manifest.py`), not of the backend. It reads the
declarations of the AST of each own unit. It keeps the source text of each template body, so
the `.slib` format does not change.
The table does not hold the closure: a second home of the closure walk in the builder would
have no other reader.

**The one third entry point: an initializer body.** Lowering makes a one-expression
`ShirBody`, with an origin of its own, from each constant initializer and each `var`
initializer. The argument: `typecheck` checks an initializer with the same helpers that
check a body expression (the propagation of the declared type, the assignment check), and
for a `var` it decides the element type of an empty container (`List.new()`, `from([])`).
Those helpers read SHIR. The other two choices put the same rule in two
places: type checks of its own in the constant evaluator, or AST copies of the helpers. The
VALUE of a constant stays the evaluator's (9.5). The body only gives `typecheck` and
`borrow` a SHIR node to check; it does not go to SLIR (8.2). The block of
the body holds one statement: a `Return` of the initializer, because the initializer gives
the value of the body as a `return` gives the value of a function.

### 6.4 Enforcement, not convention

Three gates. All are cheap, and a rule with no gate does not survive a deadline.

| Rule | Mechanism | Gate |
|---|---|---|
| No node may take a stamp | `@dataclass(slots=True)` on every node class. A stray write raises `AttributeError` | `tests/unit/test_ir_nodes_are_slotted.py` |
| A per-body pass may not read the AST | the BODY modules of `typecheck`, `lift` and `borrow` import `shir`, not `ast` | `tests/unit/test_body_passes_import_no_ast.py` |
| The backend may not read the AST | `grep -rn "semantics.ast" sushi_lang/backend/` is empty | `tests/unit/test_backend_imports_no_ast.py` |

Two sibling gates hold beside them. The ruff rule `TID251` (`pyproject.toml`) allows no
`llvmlite` import outside `backend/` and `sushi_stdlib/`, so `semantics` names no LLVM
type, which is the precondition for both IRs living there. `tests/unit/test_layering_gate.py`
holds the rule that `semantics` never imports `backend`.

The second gate reads the BODY modules only. The declaration half of `typecheck` and
`borrow` stays on the AST: a module that reads declarations only, and the declaration half
of a driver module. SHIR has no declaration, and question 4 of 6.1 allows a read of a
declaration. The gate scans each import of the AST (the node
module, `ast_walk` and the AST builder) in `passes/types/`, `passes/borrow/` and
`passes/lift.py`. A body module imports none. Each declaration module of `typecheck` is a
row of the gate (8 rows in all, and none of them is a module of `borrow` or `lift`), with each
name that it may import: a declaration node, a walk of the declarations, and the types that the
source writes. A row names no expression and no statement, with one named exception: the link
name of an extern declaration. One row reads a body: `externals.py` walks the types that the
bodies of a unit write (`body_types`, the `ptr` fence CE5009), and no expression of them.
`borrow` has no declaration module, and `effects` is a whole-program pass with its own modules
(`passes/var_changes.py`, 7.1).

The third gate has no exception. The declaration round (`codegen_llvm.py`, `driver.py`,
`functions/`) and the stdlib link set (`stdlib_linker.py`) read the table of 6.3, and the
SLIR emitter (`backend/slir/`) reads SLIR. No backend module imports the AST or reads
`Unit.ast`. The manifest of a library is a module of the compiler (6.3).

After `collect`, a pass writes a declaration field on the AST only in these cases:
`monomorphize` (the copies that it makes, 9.1), the driver (the home and the scope of a
copy that it places), the template check (the header copy that it cuts, 6.2), and `resolve`
(the interned `Result` of a spelled `Result@(T, E)` return, `FuncDef.resolved_result`, a
whole-program declaration pass). `typecheck` keeps what it resolves in its tables: the type
of a parameter in the signature record, and the folded link name of an extern declaration in
the extern table (`ExternalTable.folded`, by the namespace, the name and the position of the
name). The constant evaluator reads an alias from the namespace table each time, and it
writes no stamp and no receiver on a node.

---

## 7. SHIR: the Sushi High-level IR

**Purpose:** the substrate for semantic analysis of function bodies.

**Shape:** a tree. Nested expressions and structured control flow, because `typecheck`
and `borrow` both want them.

**Position:** built after `monomorphize`, from bodies that are already specialized, once
per copy: an instance, a copy that the copy fixpoint cuts later, or a template check body
at opaque type arguments (9.1).

### 7.1 Two passes stay behind: `scope` and `effects`

SHIR resolves a name to a `LocalRef(LocalId)`. Something must first decide **which**
binding a name refers to, and that is what `scope` does. So lowering needs `scope`'s
answer before it can build a single node.

`scope` also asks purely source-level questions: is this name declared, is it used before
its declaration, does it shadow (CE1xxx). Those are questions about what the user wrote,
like the `docs` pass.

`scope` keeps what it finds, in one table for each body:

```
Bindings : one per body, written by `scope`
  name occurrence (the `Name` node)  -> Local(LocalId) | Const(DeclId) | Storage(DeclId)
                                      | Function(DeclId) | Namespace(unit) | Type(DeclId)
  binder (the declaring node)        -> LocalId
  lambda (the `Lambda` node)         -> [Capture(name: str, local: LocalId)]
```

The kinds follow the bare-name ladder that `scope` already walks
(`semantics/name_ladder.py`). `Storage` is a unit-level `var`.

**The key is the NODE, never its span.** A hidden binder has no span by design
(`semantics/hidden_names.py`: a `_` binder, the `??` binder's hidden local), and two
nodes the AST builder synthesizes can share the span of their cause. A table keyed by
the node is valid for the tree it was built from and for no copy of it, so `scope` runs
on EVERY copy before that copy is lowered, the copies of the fixpoint (9.2) too.
The body of a template check (4.3) is lowered from the template AS WRITTEN, which `scope`
walks in the per-unit loop, so its `Bindings` exist and the check needs no `scope` run of
its own. Each type parameter stays a type as written in that body, and its
origin `TemplateCheck(TemplateId)` names the template whose opaque parameters `typecheck`
reads it at.

A `Capture` names WHAT is captured and nothing more. The type of a capture is
`typecheck`'s answer in `TypeckResults` (7.3), and `Bindings` never carries a type.

**`scope` runs on the AST and produces the binding table. Lowering consumes it. Three
passes run on SHIR: `typecheck`, `lift`, `borrow`.**

`effects` has the same problem from the other side. It is a WHOLE-PROGRAM pass
(`passes/var_changes.py`): it walks every body once, before the per-unit loop, and computes
which unit `var`s each function can change, transitively. At that point no SHIR exists, because
SHIR bodies are built inside the per-unit loop. So `effects` cannot run on SHIR without a change
to the loop, and it does not need to: it reads bodies and writes only the summary table that
`borrow` reads. The other whole-program summary, which places a call destroys, needs no such
order: only the check of a move reads it, so it is made on SLIR, after every body is lowered
(8.13).

**`effects` runs on the AST, whole-program, where it is, as every whole-program pass
does.** The line is not "two passes read bodies". It is this: a
whole-program pass runs before any SHIR exists and reads the AST, bodies included
(`collect`, `instantiate`, `unused` and `effects` each walk bodies for a name, 6.1); the
three per-body passes read SHIR; `scope` is the one per-body pass on the AST.

The pass order and every pass name stay (section 3).

### 7.2 The unit

```
ShirBody
  fn_id   : DeclId                 # the declaration this body belongs to
  origin  : Instance(is_copy) | TemplateCheck(TemplateId) | Initializer
                                   # Instance: is_copy is true for a copy of a template
                                   # Initializer: a constant or `var` initializer (6.3)
  params  : [ShirParam]
  locals  : [ShirLocal]            # from the `scope` pass
  block   : ShirBlock
  copies  : ExpandCopies           # the copies of an unrolled `expand`, by block (4.5)

ShirParam
  local      : LocalId
  ty         : TypeRef                   # the declared type (7.4)
  convention : Convention          # from the declared mode -- section 8.3
  loc        : Span                # of the receiver: the type that the method extends
  pack       : bool                # the written `...` of a value pack parameter

ExpandCopies                       # a class of `body.py`, keyed by the ShirId of a block
  record_copies(block, ranges)     # lowering, the one writer
  blocks()        -> [ShirId]      # each block that holds a copy, in id order
  ranges_of(block) -> [CopyRange]  # in the order of the start, the outer copy first
  holding(block, index) -> [CopyRange]   # the copies that hold one statement

CopyRange
  start, stop : int                # the statements of one copy; `stop` is not included

ShirLocal
  id       : LocalId
  name     : str | None            # the source name; None for a hidden local
  declared : TypeRef | None        # the type as WRITTEN, when the source has one
  loc      : Span | None
  declared_loc : Span | None       # the span of the written type
```

Every node carries `shir_id` and `loc: Span`. No node and no local carries a computed
type. A local's type is `typecheck`'s answer, in `TypeckResults` keyed by `LocalId` (7.3):
a written type is checked against it, and a binder with none (a `foreach` item, a pattern
binding, a destructuring target, a bare lambda parameter) is inferred into it. `declared`
is syntax, like `ShirParam.ty`: the user wrote it. `declared_loc` is where the user wrote
it, and a type mismatch puts its note there ("declared here").

A hidden local is a local the AST builder made: the binder of a `foreach(x?? in ...)` or of
a `foreach((a, b) in ...)`, the `let` of a `foreach(_?? in ...)`. It has no source name and no span,
and no diagnostic names it. The `_` binder of a `foreach` with no `??` binds nothing: its
source holds `Discard` (7.5). The AST builder also binds the whole value of a destructuring
`let` to a hidden name, but no SHIR node reads it, so it is not a local of the body:
`Destructure` holds the value, and SHIR-to-SLIR lowering makes its place.

`pack` is true for a value pack parameter of a template check body (`...Ts args`); its `ty`
is the pack as written (`Ts`). In an instance, each element of the pack is a parameter of
its own (`#pack_args_0`), and no element is a pack.

`copies` is a side table, and no node holds it. The monomorphize pass puts one copy of the
body of an `expand` in the enclosing block for each element of the pack (4.5), so the
copies are one sequence of statements in SHIR. Three rules need the boundary of a copy: the
dead-statement rule, the scope of each copy and the end of an element at a `break`, a
`continue` or a `return`. Lowering is the one writer: for each block that holds copies, it
records the statement range of each copy, in the order of the start, the outer copy first.
One function answers which statements of a block a path reaches (`reached_statements`,
`semantics/shir/paths.py`): in a copy of a template it stops after each statement that
ends every path, also at a `break` or a `continue`. The statement can be in a copy of an
`expand`, or it can be an `if`, a `match` or a `while (true)` as written: the arms end
every path only because one of them holds a copy that ends, or an empty pack takes away
the one `break` of the loop. The template took CE0140 as written (4.3), so such a
statement gives no diagnostic. In a body as written, a dead statement is CE0140, and
`borrow` reads on. `borrow`, its completeness check (`walk` with `reached_in`) and SLIR
lowering read it, so they do not read the statements of the later copies; `typecheck`
reads every statement (gate: `tests/unit/test_unrolled_run_end_is_one.py`).
A copy local keeps the name that the unroll gives it (`#line_x0`). The dump prints the
table on a `copies` line, by the path of each block, only for a body that has a copy.

### 7.3 Everything `typecheck` decides lives in a side table

`typecheck` RUNS on SHIR, so SHIR must exist before any type is known. No SHIR node can
carry a field whose value only `typecheck` knows, and `slots=True` on the SHIR nodes
refuses the late write.

```
ShirNode      : shir_id, loc      # and its own operands. NO type field
TypeckResults : one owner, written by `typecheck`, completeness-checked when it ends
```

**Every answer that `typecheck` gives lives in `TypeckResults`.** The one exception is
the value of a pattern (7.8). That covers more than types:

| Decision | Keyed by |
|---|---|
| the node's type | `shir_id` |
| the type of each local, written or inferred | `LocalId` |
| the type of each capture of a `Lambda` | the `Lambda`'s `shir_id`, per capture |
| the resolved `Callee` of a call (7.6), with its method type arguments and its declaring unit | the call's `shir_id` |
| the resolved `Convention` of each argument | the call's `shir_id`, per position |
| the instance type of a `StructInit`, an `EnumInit` or a `TupleInit` | the node's `shir_id` |
| the field INDEX of a `Field` (the node carries only the name) | the `Field`'s `shir_id` |
| the `LoopKind` of a loop (7.7), with the `next()` callee of a protocol walk, its type arguments, its declaring unit and its item type | the loop's `shir_id` |
| whether a `Range` is an `Iterator@(i32)` value | the `Range`'s `shir_id` |
| the `next()` that the state of an `Iterator.new` calls | the call's `shir_id` |
| the conversion that a `Cast` or a `Try` calls | the node's `shir_id` |
| the success tag, the payload types and the function's return type of a `Try` | the `Try`'s `shir_id` |
| the display type of each hole of an `Interp`, and of a `print` argument | the node's `shir_id`, per part |
| the scrutinee type of a `Match`, and its integer type for literal and range arms | the `Match`'s `shir_id` |
| the element type of each target of a `Destructure` | the statement's `shir_id`, per target |
| the value that an integer literal holds (8.5), the value of a negated integer literal, and the value of the constant that a `ConstRef` names | the `Lit`'s, the negation's or the `ConstRef`'s `shir_id` |
| the symbol of the global of the `var` that a `StorageRef` names (`global_symbol`) | the `StorageRef`'s `shir_id` |
| the source positions of a call of a function or a method with a `peek` return: the arguments whose owners the answer borrows (`sources_of`) | the call's `shir_id` |
| the lent positions of a call: the argument index of each parameter that takes a lent iterator, `nom Iterator@(T)` as written (`lent_positions_of`) | the call's `shir_id` |
| the type parameters of a call: each parameter, and the receiver, whose written type binds a type parameter, with its place in the template (`type_parameters_of`) | the call's `shir_id` |
| whether a `List@(T)` value is lent as a `T[]` at a plain or a `peek` parameter or receiver (`is_list_lend`); SLIR lowering makes the whole-list view of it | the lent node's `shir_id` |

A pattern value is not a row: a `Literal` or an `IntRange` has no row of its own (7.8).

**This is not the stamp channel of section 1.** Four differences, and each one is a reason
a stamp goes wrong:

| The stamp channel | `TypeckResults` |
|---|---|
| a field per fact, on whichever class first needed it | one table |
| declared on one class, a different set on its siblings | one declared value type |
| any pass may write, the backend included | one pass writes it |
| a missing entry was an internal error at emit time (CE0129) | completeness is checked when `typecheck` ends |

This is Rust's shape: HIR plus `TypeckResults`, read together by MIR building. Method
resolutions and field indices live inside `TypeckResults` there too.

The side tables are PER `ShirBody`. Each copy gets its own body and its own tables, so the
copy fixpoint (9.2) never collides with itself, and `shir_id` needs to be unique only within
one body.

**The table in the code.** `TypeckResults` is in `semantics/shir/typeck.py`, with one row
kind for each row of the table above. `LoweredProgram` owns it: it makes the empty table of
a body when lowering lists the body, and keeps it beside the body
(`LoweredProgram.typeck_of`). `typecheck` is the one writer (gate:
`tests/unit/test_result_tables_have_one_writer.py`), and a second answer for one key is an
internal error. A row for a position takes the node and the position as its key: a call
argument and a `print` argument by the index in the arguments, a part of an `Interp` by
the index in the parts (a text part has no row), a capture by the `LocalId` of the captured
local, and a target of a `Destructure` by its path: the index of the target, then the index
in each `Nested` level (`(1, 0)` is `b` in `let (a, (b, c)) = v`). The callee row holds the
`Callee` of 7.6 with its type arguments, the declaring unit and the variadic tail
(`ResolvedCall`, 7.4). A `Builtin` and a `BuiltinStatic` name their row of
`METHOD_TYPE_REGISTRY` by the family and the method (`BuiltinMethod`). The conversion row of
a `Cast` and of a `Try` holds a `Conversion` callee, or `NoConversion` for a numeric cast
and for a `??` that keeps its error type. The facts of a `Try` are one record (`TryFacts`),
and so are the scrutinee type and the integer type of a `Match` (`MatchFacts`). The value
row holds a value of the constant evaluator (`ConstantValue`, `semantics/const_eval.py`),
one shape for the two keys: the value that an integer literal holds at its type, and the
value of the constant that a `ConstRef` names (from the constant table, 9.5). A `ConstRef` of
a constant whose initializer has an error has no value row: the walk goes on
(`refused_before`, 7.9). With no error in the program, a constant with no value is an
internal error. An initializer has no value row: no stage reads one,
because the backend makes the global of a constant from the evaluator (8.2). The global row
of a `StorageRef` holds the symbol of the global of its `var`, from the one derivation of a
global symbol (`global_symbol`, `semantics/unit_symbols.py`): SLIR lowering names the
`Global` place with it, and the backend names the global with it. The source row of a call
of a function or a method with a `peek` return (`borrow-model.md` S10h) holds the position
of each argument in the source set of the declaration, and the receiver as the position
`-1` (`RECEIVER_POSITION`, `semantics/borrowed_return.py`). It is an answer of `typecheck`,
so it is a row and not a stamp on the AST. `borrow` reads it: the answer of
the call is a view of the owner of each source argument (7.9).
The lent row of a call holds the argument index of each parameter of the callee that
takes a lent iterator: a `nom` parameter whose WRITTEN type is `Iterator@(T)`, bare or
behind a unit alias. The one predicate is `holds_lent_iterator`
(`semantics/lent_iterator_params.py`). A type parameter `T` is no iterator, so a call of a
copy of a template reads the parameters of the template, never the substituted ones. A
call of a function value reads the declared modes and the parameter types of its function
type. A call with no such parameter has no row, and `lent_positions_of` answers the empty
set. The writer is `passes/types/lent_iterators.py`.
The type parameter row of a call has each parameter, and the receiver, whose WRITTEN type is a
type parameter, in each mode, or a written `Result@(T, E)` (`type_parameter_sites`, the same two
modules). `borrow` refuses a value that owns itself and borrows there
([CE2449](../error-catalog.md#ce2449)): no such value binds a type parameter.

The completeness check is `check_answers` in `semantics/shir/typeck_check.py`. It walks the
body through the one walk of the SHIR tree (`semantics/shir/walk.py`). A missing answer is
the internal error [CE0156](../error-catalog.md#ce0156), which names the answer, the class
of the node, its position and the body. Each expression node needs a type, the reference of
a call target too. An integer literal and a `ConstRef` need a value too. A `ConstRef` of a
constant that has no value is an internal error (`ConstRef with no value`), and so is an
initializer with no value that is no empty container (`Return with no value`). A function-typed
constant (`const fn() -> i32 F = area`) has a `ScalarConstant` whose type is the function
type and whose value is the symbol of the function. A generic function has no value there,
because a constant holds no instance: the initializer is
[CE2093](../error-catalog.md#ce2093), also at a function type that solves the type
arguments, with the text of a function type that does not solve them. When the
initializer has an error, that error is the diagnostic, and the
walk of the body ends there (`AfterAnError`, 7.9). A `var` whose initializer is an empty
container has no value, and that is no fault: its global is zero. The captures of a lambda are in
`Bindings` and not in the body, so the check cannot count them.

The body half of `typecheck` walks a SHIR body through ONE table of arms keyed on the SHIR
class, with a row for each member of `ShirStmt` and `ShirExpr` (`ARMS`), and a pattern
through its own table, with a row for each member of `ShirPattern` (`PATTERN_ARMS`), both in `passes/types/visit/__init__.py` (gate:
`tests/unit/test_typecheck_table_is_total.py`). A pattern arm takes the type of its
position and answers the place of the pattern in the matrix of the one checker; its
dispatch (`check_pattern`) writes no row, because a pattern has no type.
An arm checks its node and writes the answers of the node; the check and the answer are
one arm, so SHIR has no second inference walk. The walk of a template check reads the body
of the template as written (origin `TemplateCheck`), and the header of the check stays with
the declaration half (6.4). An expression arm takes the type of its position,
when the position has one, and answers the type of its node; the one dispatch writes that
answer as the type row of the node. A node that has an error has no answer, and a node that
reads it has none either, so the completeness check runs only when a walk ends with no error
in its body. A call is the one exception: its callee decides its type, so
a call of a function that the pass finds answers what the function yields also when the
call has an error of its own: a wrong count, an argument that does not fit, a wrong marker,
or a function that is private to another unit (CE3005, where the pass checks no argument).
A later fault of that value (an unhandled `Result`) is a fault of its own. Three operators
answer after an error of their own too, because the error does not change the type of the
value: a `??` of a `Result` answers its success value after CE0131 and CE2511, and a bitwise
operator answers the type of its left operand after CE2004, CE2510 and CE2512. So `let string
s = f()??` in a body with no channel is CE0131 and CE2002. A comparison, `and`,
`or`, `xor` and `not` answer a `bool` after an error of an operand or of their own (CE1001,
CE2005, CE2510, CE5010 for a `ptr` operand), so `let i32 x = y < 3` is CE1001 and CE2002. An arithmetic operand whose type names no type (CE2001) is no second fault
(CE2518). A call of a name that no function takes (CE2008) or that two imports bring
(CE3012) answers nothing. The display type of a hole of an `Interp` and of the argument of
`print` is the type of the value with no `peek` or `poke`. A `??` in a body with no channel
has no answer and no error of `typecheck`: the `collect` pass refuses it
([CE0131](../error-catalog.md#ce0131)), so the body holds an error, and the completeness
check does not run.

**The channel rule and `??`.** A `Return` of a body with a channel spells
`Result.Ok(...)` or `Result.Err(...)`, and any other value is
[CE2030](../error-catalog.md#ce2030); the constructor is checked at the `Result` of the
channel, so a payload that does not fit is [CE2049](../error-catalog.md#ce2049) at the
payload and [CE2031](../error-catalog.md#ce2031) or [CE2039](../error-catalog.md#ce2039)
at the constructor. A `Return` of a bare body refuses both
constructors ([CE2091](../error-catalog.md#ce2091)). An `EnumInit` of `Result` or of
`Maybe` takes its instance from the `Result` or the `Maybe` type of its position (the
channel of a `return`, the written type of a `let`, the type of a parameter, and the type of
the other operand of a comparison, `m == Maybe.None`); a variant of
an enum that is not generic (`StdError.Error`) is an instance of that enum, also behind an
alias (`geo.Sign.Plus`): the enum is the one that the namespace holds
(`NamespaceTable.lookup`). A variant of a private enum of another unit is
[CE3005](../error-catalog.md#ce3005). A `Static` call on an enum whose dot holds no
variant of the name, where no unit declares a method of the name, is
[CE2045](../error-catalog.md#ce2045); the diagnostic names the instance that the position
gives to a generic enum. A `Try` takes a `Result` only
([CE2507](../error-catalog.md#ce2507)), and answers the payload of `Ok`. Its facts are
the tag of `Ok`, the two payload types and the `Result` of the channel. Its conversion row
is `NoConversion` when the two error types are one type, and the `Conversion` callee when
a declared conversion joins the two error types (one step, an exact pair); with no declared
conversion between two error types, the `??` is [CE2511](../error-catalog.md#ce2511).

**A struct construction.** A `StructInit` of a struct that is not generic is an instance
of that struct, also behind an alias: the struct is the one that the namespace holds. Each
field goes through the one argument check (`arguments.check_arguments`) at the type of its
field, in the declaration order. A struct is never variadic: a bloom argument (`xs...`)
is [CE0120](../error-catalog.md#ce0120) at the argument, and the fields are then not checked,
as on a method call. The caret covers the whole `xs...`: the `marker_loc` of a bloom `Arg` is
the span of the spread. The refused construction has no instance, so it is unknown to
`borrow` (7.9): `borrow` reads `xs` and does not take it, and a later use of `xs` gives no
CE2405. A positional construction with a wrong count is
[CE2027](../error-catalog.md#ce2027) at `decl_loc`, and a field that does not fit is
CE2028, or CE2083 in a named construction, at the field. A named construction with
`names` is [CE2080](../error-catalog.md#ce2080) (a name that the struct does not
declare), else [CE2081](../error-catalog.md#ce2081) (a repeated name), else
[CE2082](../error-catalog.md#ce2082) (a missing field), at `decl_loc`, and each field is
then checked with no type of its position. A private struct of another unit behind an
alias is [CE3005](../error-catalog.md#ce3005) at `decl_loc`, and its fields are not
checked; a named one is then CE6104 at the construction. A
`StructInit` of a type name that is no struct (`Sign(1)`) is
[CE2008](../error-catalog.md#ce2008) at `decl_loc`, and a named one (`Sign(x: 1)`) is
[CE6104](../error-catalog.md#ce6104) at the construction too; a name whose function the
`collect` pass refused ([CE1005](../error-catalog.md#ce1005)) gives no second error, and
the body holds that error. A construction gives its fields no
convention: a field takes its value by position (7.9). A node that has an error has no
answer. A struct whose name the unit lost is an internal error.

**A construction of a generic type** (`visit/constructions.py`). A `StructInit`, an `EnumInit`
and a static of a generic type take the instance from the position when the position holds an
instance of the type. Else the arguments solve the type parameters through the one leading
solver (`solve_leading_type_args`), and each argument is checked one time. An argument that
takes its type from its position (a `Maybe.None`, an empty `from([])`) waits for the other
arguments. A construction that nothing solves is [CE2112](../error-catalog.md#ce2112), or
[CE2065](../error-catalog.md#ce2065) when two arguments disagree. The instance is looked up or
interned, never rebuilt (`intern_constructed_instance`), and it is the instance row of the node.

**A field read.** A `Field` checks its base at no type of its position. The type of the
base with no `peek` or `poke` decides the field. A field of a struct, and an element of a
tuple (`t.0`), answers the type that the struct declares for it, and its index is the
field index row. A field of a constant is a field read too, also behind an alias
(`geo.ORIGIN.y`). A name that the type does not declare is
[CE2106](../error-catalog.md#ce2106) at `member_loc`. A struct, a tuple, an enum (a
`Maybe` and a `Result` too), an array, a primitive, a `string`, a function type, a `ptr`
and an opaque type parameter can have this fault. A note says when the name is a method of
the type, and a help names the field that is near, or the fields of the type. A base of a
type whose name the unit lost, and a base of a type that has no rule here, are an internal
error.

**A tuple.** A `TupleInit` checks each part at the element type of its position, when the
type of its position is a tuple with as many elements, else at no type. It answers the
tuple of the part types with no `peek` or `poke` (`intern_tuple`), and that tuple is its
instance row too. A tuple that does not fit its position is a fault of the position, which
compares the whole tuple: `let (string, i32) t = (1, 1)` is CE2002 at `(1, 1)`. A `Borrow`
in a tuple part is CE2002 at the part. A tuple holds values, so a part does
not take a `peek T` or a `poke T`: `(peek s, 1)` is "cannot assign peek string to
string", also where the position gives no type. A tuple with an error in a part has no
answer.

**A field write.** An `Assign` whose target is a `Field` is a field write. The target is
checked as a field read, and the value at the type of the field: a value that does not
fit is CE2002 at the statement. A write into a field of a constant, at any depth, is
[CE2096](../error-catalog.md#ce2096) at the statement, and the value is then checked at no
type. The rules of a write through a borrow and of a read-only place are rules of
`borrow`. An `Assign` of an `Index` is an element write (see "An array" below), and an
`Assign` of a `StorageRef` is a rebind of a `var` (see "A `var`" below). The target of a
rebind is a place: a `LocalRef`, a `StorageRef`, a `GlobalRef` of a C global (CE5016), a
`Field` or an `Index`. Any other target (a literal, a call, a method call, an operator, a
`Slice`) is [CE2130](../error-catalog.md#ce2130) at the target, and the value is then
checked at no type.

**A destructure.** A `Destructure` first finds what each target wants. A
binder with a written type wants that type, and the written type is checked as the type of
a `let` is checked ([CE2001](../error-catalog.md#ce2001)). A `Place` wants the type of its
place. The place is a `LocalRef`, a `StorageRef` or a `Field`, and it is checked as the
target of a rebind or of a field write, and an `Index` as an element write: a field or an element of
a constant is CE2096 at the place. A `Place` of a C global is CE5016, and a `Place` of any
other expression is CE2130 at the place; that target then wants no type. A bare
binder and a `_` want no type, and a `Nested` target wants
what its targets want. Then the value is checked. A `TupleInit` with one part for each
target checks each part at what its target wants, also at a nested level, so a literal takes
the type of its binder or of its place: `let (u8 a, b) = (300, 1)` is
[CE2073](../error-catalog.md#ce2073), and `(small, big) := (200, 5000000000)` types each
literal as `small := 200` does. Any other value is checked at no type. A `Result` value is
[CE2505](../error-catalog.md#ce2505) at the value. Then each target takes its element, and
the path of the target keys its element type row. The value has one element for each
target, else it is [CE2117](../error-catalog.md#ce2117) (no tuple) or
[CE2120](../error-catalog.md#ce2120) (the count), at the value for the top level and at
`Nested.loc` for a nested level. A bare binder takes the type of its element. A binder with
a written type takes that type, and a place keeps its own type: an element that does not fit
is CE2002 at the written type or at the place, with no note, and the binder is refused as
the local of a `let` is refused. After an error of the value or of a level, a bare binder of
that level has no type, so a later use of it adds no diagnostic. Whether a target owns or
borrows its element is a rule of `borrow`.

**An array.** The arm of an `ArrayInit` (`passes/types/visit/arrays.py`) gives the element
type of its position (the `T` of a `T[N]` or a `T[]`, also under `peek` or `poke`) to each
run. The value of a `Single` and of a `Repeat` is checked at that type, a range run is
checked by the arm of a range, and a count is an `i32` position. ONE reader of the runs
(`plan_runs`, `semantics/array_runs.py`) serves the arm and the AST constant evaluator: it
reads each count and each range with the fold, and it reports
[CE2017](../error-catalog.md#ce2017), [CE2019](../error-catalog.md#ce2019),
[CE2020](../error-catalog.md#ce2020) and [CE2125](../error-catalog.md#ce2125). An element of
another type than the first is [CE2013](../error-catalog.md#ce2013). A fixed literal answers
`T[N]`, also after CE2013, so its position adds its own error. A dynamic
literal answers `T[]` only when its elements agree. An empty one answers the `T[]` of its
position, else it is CE2111. A declared size that the literal does not fill is
[CE2011](../error-catalog.md#ce2011) in a `let` and in a constant initializer. An `Index`
answers the element type of its base, or `u8` for a `string`. A base that is no array is
[CE2114](../error-catalog.md#ce2114), and a readable index out of the range of a `T[N]` is
[CE2012](../error-catalog.md#ce2012) or [CE2056](../error-catalog.md#ce2056). A `Slice`
answers `T[]`: a `string` base is [CE2122](../error-catalog.md#ce2122), and readable bounds
that go down are CE2125. An element write (`a[i] := v`) checks the value at the element
type. A write of a character of a `string` is [CE2113](../error-catalog.md#ce2113), and an element of a
constant is CE2096. Every index position (an index, a slice bound, a repeat count, the position
or count argument of a built-in method) goes through ONE seam (`check_index_operand` and
`reject_non_index`, `passes/types/arrays.py`, docs/adr/0001-index-width-i64.md). A bare
integer literal, also under a `~` or a negation, takes `i64` from the position, and a negated
byte literal below zero is [CE2073](../error-catalog.md#ce2073) for `u8` at the negation. Any other value gets no type from the position. A value of any integer type fits, and gets
the index row of `TypeckResults`, which SLIR reads to widen it to `i64`; a type that is no
integer is [CE2121](../error-catalog.md#ce2121), or [CE2006](../error-catalog.md#ce2006) for a
method argument. A range bound is of the item type of its range (`range_item`, `visit/ranges.py`). The array method family has its arm in `FAMILY_ARMS` (`check_array_method`). It
refuses, in this order: a method that changes a constant (CE2096, also behind an alias), a
receiver of the wrong kind ([CE2023](../error-catalog.md#ce2023)), a wrong count
([CE2009](../error-catalog.md#ce2009)), and then each argument by the rule of the row of the
method in `_ARRAY_METHODS`. The call answers the type of its row after each fault.
`starts_with` and `eq_range` take a `T[]`, a `T[N]` and an empty `new()` as their argument. The
slot argument of `push` and `insert` is `Owned`, because the slot takes it by position. Every
other argument is `Guaranteed`, and a `nom` on it is [CE2427](../error-catalog.md#ce2427). A
repeat count of a fixed literal that the compiler cannot read is
[CE2017](../error-catalog.md#ce2017), also in an argument
position.

**An initializer body.** Before the walk of the initializer body of a constant or a `var`
(6.3), the constant evaluator reads the initializer at the declared type, with the reporter
of the pass (9.5). It reports what is not constant ([CE0108](../error-catalog.md#ce0108)), an
overflow ([CE2077](../error-catalog.md#ce2077)), a division by zero and a cycle
([CE0109](../error-catalog.md#ce0109)), and the walk does not run after an error of the
evaluator. An empty container (`List.new()`, `from([])`) allocates nothing: the evaluator
does not read it. The `Return` of the body checks its value at the declared type, as a `let`
does: a value that does not fit is [CE2002](../error-catalog.md#ce2002) at `name = value`,
with a note at the declared type. The value that the evaluator gave only decides the internal error
above; the pass writes no row for it. The `borrow` pass walks an initializer body as any
other body. The constant evaluator makes each value of an initializer, so each value there
is a new value: the `Return` adopts its value, and a constant that the initializer names is
read, not moved (7.9).

**A `var`.** A `StorageRef` answers the declared type of its `var`, bare or behind an alias
(`t.count`), from the record that the namespace table of the body holds
(`NamespaceTable.constant_record`, the one lookup of a constant and a `var`). The pass
writes the global row of the node: the symbol of the global of the `var`, from
`global_symbol` (`semantics/unit_symbols.py`). Another unit's private `var` is
[CE3005](../error-catalog.md#ce3005), bare or behind an alias, and a bare name that two
imports bring is [CE3012](../error-catalog.md#ce3012), as for a constant. A rebind of a
private `var` of another unit behind an alias is [CE3005](../error-catalog.md#ce3005) one time, and
the text names a variable. A rebind of a `var` checks its value at the type of the `var`, as
a rebind of a local does: a value that does not fit is CE2002 at the statement. A `var` has
an address, so a field write and an element write of it are checked as those of a local,
with no CE2096.

**A cast.** The arm of `as` (`check_cast`, `passes/types/expressions.py`) answers the
target type. A cast between two numeric types, and a cast to the type of its operand, call
nothing: the conversion row is `NoConversion`. Any other pair is
[CE2014](../error-catalog.md#ce2014). In the body of a conversion, a cast of the pair of
that conversion is [CE2523](../error-catalog.md#ce2523), with a note at the conversion. A
refused cast still answers its target type and has the row `NoConversion`, so the node that
reads it and `borrow` check it too. An opaque type parameter has no other rule: `v as T`
with `v` of the type `T` calls nothing, and each other cast to or from `T` is CE2014 with a
note at the parameter. A cast between two error types that a declared conversion joins
(`find_conversion`) calls it: the conversion row is the `Conversion` callee, whose `DeclId`
names the written name `<source>.as` of the body. A cast to or from `ptr` is
[CE2014](../error-catalog.md#ce2014), as any other pair that is not numeric: a `ptr` cannot
be made from an integer, and an integer cannot be made from a `ptr` (`docs/ffi.md`, "No
danger zone, no `ptr`"): `0 as ptr` and `p as i64` are CE2014 at the cast. A cast of a `ptr` to `ptr` is a cast to the type of its operand, and
calls nothing. So a `ptr` cast is no `Cast` rvalue of SLIR.
An integer literal directly under a cast to an integer type, also under a negation there,
has the target type, and the pass does not check its range: the cast keeps the bits that
the type holds (`300 as u8` is 44). The fold reads that operand at the target type too
(`fold._cast`). Any other operand of a cast gets no type from its position.

**A method call.** A `Call` with a `Dotted` target types its receiver first, at no expected
type. Then the ladder of the call (`resolve_dotted`, `passes/types/calls/dotcall.py`) finds
the callee in one order: the family of `METHOD_TYPE_REGISTRY` that claims the receiver and
the name (the claim puts a perk implementation before a family that yields to it), then a
perk implementation, then an extension method of the name in any unit. Last, a `List@(T)`
receiver that no extension of its own answers is lent as a `T[]`: the family and the extension
of the `T[]` answer, and the receiver gets the lend row. Else nothing answers. A
call that nothing answers is [CE2008](../error-catalog.md#ce2008), except when the collect
pass refused an extension of that name on that type. A perk template that gives the method and
whose target bound fails for the receiver has no copy, and its call is
[CE4006](../error-catalog.md#ce4006) with a note at the bound (`_answer_from_template`,
`calls/methods.py`). A family answer is the callee row
`Builtin(recv, BuiltinMethod)`, and only `MethodFamily.callee` makes the `BuiltinMethod`,
so its family is always a row of the table (gate:
`tests/unit/test_dotcall_ladder_is_one.py`). The ladder puts each fact in a row: the callee, its type
arguments and the declaring unit in `ResolvedCall`, the mode of each parameter in a
convention row, the family in `BuiltinMethod`, and the type of the receiver in the type row
of the receiver. The convention of the receiver is a fact of the callee: the answer of the
receiver partition for a `Builtin`, and the declared mode of `self` for a `Method` (8.3,
7.6). The ladder runs for a receiver of every type. A family answer goes to the arm of its
family in ONE table, `FAMILY_ARMS` (`passes/types/visit/calls.py`), keyed by the name of
the family in `METHOD_TYPE_REGISTRY`, and no arm compares a family name of its own (gate:
`tests/unit/test_family_tables_are_registry_rows.py`). Each family has its arm
there but `foreign_ptr`: a `ptr` receiver goes to its own arm before the ladder
(`check_foreign_ptr_call`, `passes/types/visit/extern_calls.py`), and that arm also gives
[CE5011](../error-catalog.md#ce5011) for a method that the family does not hold. A family
with no arm is an internal error. A receiver that is not of a built-in type and that no family
claims, and no extension method of a plain type answers (see below), is an internal
error. A perk method that is no contract method is a `Method` callee (7.6). An opaque type
parameter that a constraint gives `Clone` has the family of the derived `clone`, and a
contract constraint the family of the contract (`promised_contract_family`). In an instance,
the same call is the family of the concrete type.
The primitive family has its arm: a primitive method takes no argument (a wrong count is
[CE2009](../error-catalog.md#ce2009) from the arity row of the family), and the call yields
the type of its row in `PRIMITIVE_METHOD_RETURNS`. A wrong count does not stop the call
from yielding that type. The `string` family has its arm too. A string method has the
arguments of its row in `METHOD_SPECS` (a wrong count is
[CE2009](../error-catalog.md#ce2009) from the arity row of the family, and a wrong argument
type is [CE2006](../error-catalog.md#ce2006) from the one argument check), and the call
yields the return type of its row. A wrong count skips the argument types. The `result` and `maybe`
families have their arms too. `is_ok`, `is_err`, `is_some` and `is_none` yield a `bool`,
`realise` and `expect` yield the payload `T`, and `err` yields a `Maybe@(E)`. A wrong count
is [CE2009](../error-catalog.md#ce2009) from the arity row of the family, and it skips the
argument types. The one argument check reads the default of `realise` at the type `T` and
the message of `expect` at `string`. A value of another type is
[CE2503](../error-catalog.md#ce2503) at the argument, and each argument borrows. The call
yields its type after either fault. `realise` on a `~` payload is
[CE2506](../error-catalog.md#ce2506) at the call, and the pass does not check its
default. The call still yields `~`, so a binding of another type is a mismatch too. One table row holds the argument types and the return type of each method
(`WrapperMethodRow`, `semantics/generics/maybe.py` and `results.py`). The derived `clone`
family has its arm too: `x.clone()` of a struct or an enum takes no argument and yields the
type of `x`. A type that holds a resource has no copy
([CE2431](../error-catalog.md#ce2431), with the `.share()` help;
[CE4018](../error-catalog.md#ce4018) for an opaque type parameter), and a wrong count is
[CE2009](../error-catalog.md#ce2009). The call yields its type after either fault.
`f.clone()` of a named function is a copy of the function value. The arms of
the `List`, the `HashMap` and the `Own` family ask the same rule (`reject_uncloneable`). The
arm of the `Own` family (`check_own_method`, `passes/types/visit/own_methods.py`) checks a
`clone` of an `Own` whose payload holds a resource first, then the count, then the value
of `alloc` called on an `Own` value at the type `T` ([CE2006](../error-catalog.md#ce2006)),
and the call yields the type of its row (`OwnMethodInferrer`): `T` for `get`, the
`Own@(T)` for `clone` and `alloc`, `~` for `destroy`. `alloc` called on an `Own` value
compiles, and it answers a new `Own@(T)`. The arm of the
`HashMap` family (`check_hashmap_method`, `passes/types/visit/hashmap_methods.py`) checks
the count first, then the key of `insert`, `get`, `contains_key` and `remove` at the type
`K` and the value of `insert` at the type `V` ([CE2006](../error-catalog.md#ce2006)), and
the call yields the type of its row (`HashMapMethodInferrer`) after each fault. The key
rules of a map ([CE2054](../error-catalog.md#ce2054),
[CE2055](../error-catalog.md#ce2055), [CE2058](../error-catalog.md#ce2058)) are a rule of
its written type (`reject_unusable_key`), and never of a call or of `HashMap.new()`. A method with a
signature row (`map_err`, `or_err`) has a method-level type parameter, and one arm checks it
from that row (`check_signature_method`, `passes/types/visit/signature_methods.py`), in this
order: a wrong count is [CE2009](../error-catalog.md#ce2009) and the call answers
nothing more; then the argument is typed with no type from its position, and its type
solves the instance through the solver that the AST half shares
(`settle_builtin_instance`): an unsolved type parameter is
[CE2063](../error-catalog.md#ce2063), and a solved one in an `E` position that is no error
type is [CE2084](../error-catalog.md#ce2084); then the argument is compared with the
parameter of the instance ([CE2006](../error-catalog.md#ce2006), `compare_argument`) and its
`nom` marker with the declared mode ([CE2427](../error-catalog.md#ce2427)). The call answers
the `Result` of the instance. The receiver of each is `Owned` (8.3), and the read-through
of `or_err` over a borrowed `Maybe` is a rule of `borrow` (8.3). The `array` family has its
arm too (see "An array" above). The iterator family has its arm too
(`check_iterator_method`, `passes/types/visit/iterator_methods.py`). It solves an adapter
with the same solver. A method type parameter that nothing solves is
[CE2063](../error-catalog.md#ce2063), and the pass
then checks no mode of the arguments. The hash of an array is the `array_hash` family, which a
`Hashable` implementation overrides. Its call is a contract call, which SLIR lowering makes
the intrinsic `hash` (7.6, 8.6). The arm of the family is in `visit/contract_calls.py`,
with the arms of the `derived_hash` and the `contract` families.

**A reference `let`.** The local of `let peek T x = <place>` and of `let poke T x = <place>`
gets the type of its place (8.2), and the `Borrow` value is checked at that type: a place
of another type is [CE2002](../error-catalog.md#ce2002). A value that is no place (a call,
a literal, a slice, a `get()` of no `Own`) is [CE2404](../error-catalog.md#ce2404). A place
is a local, a `var` or a constant, a field or an element of one, the pointee of an `Own`
(`o.get()`), or the value slot of a map (`m.get_or_insert(k, v)`). `places.is_place_call` is
the shape of the two calls, which `typecheck`, `borrow` and SLIR lowering read.

**An extension method and a static.** A type is PLAIN when it is a primitive, or a struct
or an enum that is no instance of a generic type and whose name the unit did not lose
(`_is_plain`, `passes/types/visit/calls.py`). The extension rung of the ladder on a plain
receiver resolves through `resolve_extension_method` with the span of the call, and the one
choice of the visible declaration (`_choose_visible`) reports
[CE3005](../error-catalog.md#ce3005), [CE3022](../error-catalog.md#ce3022) and
[CE3023](../error-catalog.md#ce3023) at the call (R4 to R7, C3 to C5). The callee row is
`Method(recv, decl, receiver)`, and `ResolvedCall.unit` is the declaring unit of the
method. A plain struct or enum with no method of the name is CE2008 at the call; when the
collect pass refused an extension of that name (`declaration_was_refused`), the call
reports nothing more and the body holds that error. A `Static` target `T.m(...)` names a
plain type, also behind an alias, where the type is the one that the namespace holds and a
private type of another unit is CE3005. Its static resolves through
`resolve_extension_method(static=True)`: instance against static is still the one filter
there. A type with no static of the name is [CE2102](../error-catalog.md#ce2102), with the
help that names an instance method of the name. This holds also where no position gives the
instance of the generic type. An enum is [CE2045](../error-catalog.md#ce2045). The callee
row is `Static(ty, decl)`. A wrong count is [CE2009](../error-catalog.md#ce2009), and the
pass then checks no mode of an argument. Both kinds
check their arguments with the one argument check, at the declared mode of each parameter
(`CalleeKind.METHOD`, `CalleeKind.STATIC_METHOD`), and the call yields the `Result` of the
channel of the method, or its bare return value, also after an error of an argument. A
`self` in the body of a static is the error hole [CE0134](../error-catalog.md#ce0134) of
lowering. An array of a plain element that owns nothing (`i32[]`, `u8[3]`) takes the
extension methods of a concrete target (`extend i32[] total()`) as a plain type does
(`_takes_user_methods`). A method of a `T[]` that no concrete target declares is the copy
of a template (`extend@(T) T[]`), and so is a method of a generic target and a method with a
method-level type parameter: `resolve_user_method` (`visit/method_templates.py`) asks the
extension rungs, then solves a method-level parameter from the arguments with the one leading
solver. The copy is cut for the call, and it is one body of the copy fixpoint. A copy with
solved method arguments has its own row (`ExtensionTable.method_generic_copies`), because it
is no answer of (type, name), and `ResolvedCall.type_args` gives them to the symbol. A payload
method on a `Result` or a `Maybe` that no method of
the wrapper answers (`xs.first_big().doubled()`) is [CE2515](../error-catalog.md#ce2515)
at the call, with a note at the receiver, through the one emitter
(`reject_unhandled_channel_chain`, `calls/methods.py`). A static of a primitive type name
(`f64.from_bits`, `string.from_bytes`) is the callee row `BuiltinStatic` (7.6), and its
one argument goes through the one argument check at the type and the mode of its row of
`PRIMITIVE_STATICS`. A static of a built-in container (`List.new`, `List.with_capacity`,
`HashMap.new`, `Own.alloc`) is the callee row `BuiltinStatic` too: its instance is the one
that its position gives, and each argument goes through the one argument check at the
convention of `argument_conventions` (8.3). A perk method is the `Method` of 7.6
(`passes/types/visit/perk_calls.py`): a written call of the `drop` of the predefined `Drop`
perk is [CE4020](../error-catalog.md#ce4020), a wrong count says no more about the
arguments, and an opaque receiver has the method that a constraint promises. These calls
are an internal error: a receiver of a kind that takes no user method (an iterator), and a
call through a field of a function type that no method of the struct names.

**A `peek` return.** A free function, an extension method and a static with a `peek T`
return (`borrow-model.md` S10h) are typed as any other callee of their kind: the type of
the call is `T`, or the `Result` of `peek T | E`. The arm also writes the source row of the
call (`record_call_sources`, `passes/types/borrowed_returns.py`): the position of each
argument in the source set of the declaration, and -1 for the receiver. The source set is
the one answer of `semantics/borrowed_return.py` (`sources_in`): a borrowed `self`, and
each parameter with no `nom` whose type owns a resource, with each type parameter as a
type that owns. The faults of a declaration are reported at the declaration, one time for a
template: an empty source set is [CE2438](../error-catalog.md#ce2438), and an `E` that owns
a resource is [CE2442](../error-catalog.md#ce2442). The AST builder refuses a `peek` return
on a lambda and on a perk method (CE2439) and on a `nom self` method (CE2440). A function
with a `peek` return named as a value is [CE2441](../error-catalog.md#ce2441), at the name.

**A stdlib function.** Every free function of the stdlib is Sushi source, so a call of one
is a `Free` callee as the call of any function of a unit is. `<sys/process>` is Sushi source
(`src_sushi/sys/process.sushi`): the `!` of `exit` marks the callee row
(`ResolvedCall.never_returns`, docs/design/never-return.md), and `run` has the variadic
tail of 7.4. The registry path (the signature tables, the `Stdlib` callee) was removed when
`<net/socket>`, its last module, became Sushi source.

**A late instance.** The `instantiate` and `monomorphize` passes collect only the instances
that the program writes: an explicit type argument, a written type, and a generic function
value against the type of its position. They type no expression,
so every call that only its arguments solve is a late instance. The arm of
a generic call (`visit/generic_calls.py`) makes the late request directly: the analyzer cuts
the copy at once, and the arm reads the signature of the copy, because the arguments of the
call are checked against it. The callee row of the call (`ResolvedCall`) records the instance,
its type arguments and its declaring unit. The copy fixpoint (9.2) places the body of the copy
and reads no row, and no pass reads an AST stamp for a late instance. The request gives the key
of the copy whose body makes the call, and the growth rule reads that chain (CE0151). The
identity of a late copy keys on its unit, its name and its type arguments, as the identity of
each instance does (8.2). A late copy of a perk implementation for a generic struct or enum
target comes from the miss hook of the perk-implementation table, which also cuts the copy of
an array target (`on_perk_miss`, `PerkCopies`, `semantics/generics/perk_copies.py`): a hook of
a table, and no shape of the IR. A question about the perk registers the header of the copy:
the implementation with no method, so the type implements the perk. A question about a method
cuts the copy of that ONE method (#1524), as a call cuts the copy of a generic function: a
method that no question reaches has no copy. The backend calls one method of a predefined perk
with no call in a body (`drop`, `eq`, `compare`, `to_str`, `hash`), so the header cuts that
method at once; such a method that grows on its own is CE0151 also when the program never uses
it, where its function twin compiles (a known difference). The copy fixpoint places the body of each copy in the home unit of its
template and checks it. The key of a copy holds the type, the perk and the method, and its
chain is the chain of a function (ruling of 2026-12-12: a perk chain behaves as a function
chain): the call that cut the copy gives its site, and the copy whose body makes that call is
its parent. The growth rule (CE0151) judges each copy when it is cut, and counts the earlier
copies of the same method of the same template. So two growing methods give two CE0151, two
calls of one method (`w.deep() + w.deep()`) and two methods that call each other give one, a
method that does not grow (it rotates its type arguments) gives none, a call that only reaches
another method on a larger copy (`w.b()` in `a`, and `b` calls nothing) gives none, and a
method that no call reaches gives none, also when the program names a deep instance. A refused
copy answers its call, and its body is not placed. At the bound of the fixpoint, each copy that
waits is refused at its call. A perk implementation on one instantiation (`extend Box@(string) with Show`)
whose instance no early pass interned is dropped before the per-unit loop; when a late cut
interns the instance, the copy fixpoint puts the implementation back into its unit and checks
it as it checks a perk copy. No path of `typecheck` types an AST expression, and a family row
of `METHOD_TYPE_REGISTRY` holds its claim, its argument count and its parameter modes.

**A refusal on the late path.** A constraint refusal of a late request goes to the reporter
of the body that makes the call. A copy of a refused template reports nothing, so a refusal that the template check gives at the same
site is not given again for the instance. A refusal that a copy names at its cut (a written
type, a generic function value) is muted by the same rule, through the template of the copy
that names it (`Monomorphizer.in_refused_copy`). A late refusal does not stop the analysis,
and a copy whose cut refused an instance gets no check: the refusal stands, as for an
extension copy.

The arm of a construct that the pass does not type is an internal error (CE0000,
`dispatch.unhandled`), never a skip.

`--dump-shir` prints three answers in place. The resolved callee prints in place of the
`CallTarget` (`Call(Free(@decorate), ...)`; `println` is `Intrinsic("println")`). Each
argument of a `Call` prints as `(value, Convention)` with its resolved convention. The type
of each local is its `LocalId` row. No other answer prints. Where the table holds no answer
for a node, the dump prints the written form, so a body that `typecheck` refused or did
not reach prints as lowering made it.

### 7.4 Expressions

| Node | Fields |
|---|---|
| `Lit` | `value: Constant` |
| `LocalRef` | `local: LocalId` |
| `ConstRef` | `const_id: DeclId`; the value is already computed (9.5) |
| `StorageRef` | `decl: DeclId`; a unit-level `var`, a PLACE with an address (`unit-storage.md`) |
| `GlobalRef` | `decl: DeclId`; a function used as a value, or a C global of an `unsafe external` block (`libc.environ`) |
| `Field` | `base: Expr`, `name: str`, `member_loc: Span`; a struct field or a tuple element (`"0"`). `member_loc` is the span of `.name`, where a diagnostic of the member points. The index is `typecheck`'s (7.3) |
| `Index` | `base: Expr`, `index: Expr`, `unchecked: bool` (4.9) |
| `Slice` | `base: Expr`, `start: Expr`, `end: Expr`, `inclusive: bool`; a borrowed view (`slices.md`) |
| `Call` | `target: CallTarget`, `args: [Arg]`; the resolved `Callee` is `typecheck`'s (7.3) |
| `Unary` | `op: UnOp`, `operand: Expr` |
| `Binary` | `op: BinOp`, `lhs: Expr`, `rhs: Expr` |
| `Cast` | `operand: Expr`, `target: TypeRef`; a numeric cast or a conversion (4.8) |
| `Borrow` | `place: Expr`, `mode: BorrowMode` |
| `Take` | `place: Expr`; a marked field take `nom s.out` in a `let` or a `return` |
| `Try` | `inner: Expr`; `??`, kept whole for `borrow` and for the diagnostics |
| `Lambda` | `params: [LambdaParam]`, `ret: TypeRef \| None`, `err: TypeRef \| None`, `body: ShirBlock`, `expr_body: bool`, `captures: [LocalId]`; `captures` holds the locals of the enclosing body that it reads, as lowering takes them from `Bindings`, in the order of their first use. It stays in the tree through `borrow`; `lift` describes it in `LiftResults` (9.8) |
| `StructInit` | `decl: DeclId`, `fields: [Arg]`, `written_order: [int]`, `names: [str] \| None`, `named: bool`, `decl_loc: Span`; `fields` in the declaration order; `named` is true for a named construction; `decl_loc` is where a diagnostic of the written type points |
| `EnumInit` | `decl: DeclId`, `variant: str`, `payload: [Arg]`, `decl_loc: Span`; `decl_loc` is the span of the written type path (`geo.Sign`) |
| `TupleInit` | `parts: [Expr]` |
| `ArrayInit` | `kind: Fixed \| Dynamic(new: bool)`, `runs: [ArrayRun]`; `new` is true for `new()` and false for `from([...])`, so a diagnostic names the form that the source writes |
| `Range` | `start: Expr`, `end: Expr`, `inclusive: bool`, `reverse: bool` |
| `Interp` | `parts: [Str \| Expr]`; kept whole so `typecheck` reports per part |
| `Hole` | `ast_class: str`, `codes: [str]`, `member: UnknownMember \| None`, `named: str \| None`, `call: ShirNode \| None`, `type_args_loc: Span \| None`; a construct that lowering does not handle (`semantics/shir/nodes.py`). `ast_class` names its AST class. A hole with `codes` is an ERROR HOLE, and the other fields are its data; the text after the `CallTarget` block gives each one. A hole with no codes is the backstop of an AST class with no lowering row |

```
CallTarget = Named(ref: Expr, type_args: [TypeRef], type_args_loc: Span | None)
                                             # a scope-resolved name, or any callable expr
           | Dotted(recv: Expr, name: str)   # x.f(...) -- built-in, extension, perk, adapter
           | Static(ty: TypeRef, name: str)  # Vec.at, List.new, Iterator.new, f64.from_bits
           | BuiltinFn(name: str)            # print, println: no declaration, no receiver

Arg      = (value: Expr, marker: Convention | None, bloom: bool, marker_loc: Span | None)
LambdaParam = (local: LocalId, convention: Convention)
ArrayRun = Single(Expr) | Repeat(value: Expr, count: Expr) | RangeRun(Range)
```

A `Repeat` run `[v; n]` evaluates its value first and then its count, in the written order.
The value is the first field of `Repeat` and the count the second, and SHIR-to-SLIR lowering
evaluates each into a temp in the field order.

A `TypeRef` is a type as WRITTEN: the `typesys.Type` the AST builder made from the
annotation, concrete in an instance and as written in a template check, which reads it at
the opaque parameters (4.3). It is syntax, so it may stand on a node (`Cast.target`,
`Static.ty`, `ShirLocal.declared`, `ShirParam.ty`). What a written type RESOLVES to in a
position is `typecheck`'s (7.3).

`CallTarget` is what the SOURCE says; the closed `Callee` of 7.6 is what `typecheck`
resolves it to (7.3). The split exists because lowering runs before `typecheck`: `x.f()`
cannot know whether `f` is a built-in, an extension, a perk method or an iterator adapter
until the type of `x` is known. `Static` covers a call on a type name, user or built-in,
`hm.HashMap.new()` behind an alias included; it has no receiver EXPRESSION at all.

The type arguments that a call writes (`identity@(i32)(5)`) stand on the callee:
`Named.type_args`, each a `TypeRef`, empty when the call writes none, and `type_args_loc` is
the span of the list, where a wrong count is reported (CE2062). A call through a
namespace (`geo.nothing@(i32)()`) is a `Named` of a `GlobalRef` too, so the same field
holds them. Lowering resolves no type argument; the instance that the call names is
`typecheck`'s (7.3). The grammar also parses type arguments after a type or a value and
a dot (`Vec.at@(i32)(1)`, `xs.get@(i32)(0)`), but the language refuses both (CE6102), so
`Static` and `Dotted` have no such field, and that form is a hole.
A struct construction takes no type arguments either (`Pair@(i32, i32)(1, 2)`, also behind
an alias), and the language refuses a named argument outside a struct construction
(CE6104). Each of these forms is an ERROR HOLE: the program always has an error from a
later pass, so the hole never stops the compile under `SUSHI_SHIR_STRICT=1`, as the hole of
a name with no declaration does not. Three more forms are error holes by
the same rule: a slice with a reversed range (`data[(0..3).rev()]`, CE2122), a call of a
name that the namespace does not hold (`geo.twicee(21)`, CE2008), and a member of a type
that is no variant (`Sign.Nope`, CE2045; a static outside a call is one too). A `poke` of a
constant (`bump(poke STEP)`) is NOT an error hole: it is a `Borrow` of a `ConstRef`, and
`borrow` refuses it (CE2400, 7.9). A `break` or a `continue` outside a loop (CE1003, which
the `scope` pass reports) is an error hole: lowering counts the loop bodies as the `scope`
pass counts them, so `borrow` never meets a jump with no loop, and one that reaches it is an
internal error.

An error hole CARRIES the code of the error that it stands for (CE6102, CE6104, CE2122,
CE2008, CE2045, CE1003; for a name with no declaration, the codes CE1001, CE1002 and CE0144).
The error hole of a member of a type that is no variant (`Sign.Nope`, `geo.Sign.Nope`) also
carries the data of its message: `member: UnknownMember(written, name, name_loc)`, the
written type with its alias, the member, and the span of `.member`. Lowering sets it from
the source; no pass fills it. The error hole of a call of a name that the namespace
does not hold (`m.nope(1)`, CE2008) carries a `member` too: the alias, the name and the span
of the call. The error hole of a named argument (CE6104) carries `named`, the first name
that the call writes (`dy` in `p.shifted(dy: 5, dx: 0)`). Every other hole has
`member: None` and `named: None`. `typecheck` reads a `member`:
when the written type names an enum, the hole is [CE2045](../error-catalog.md#ce2045) at
`name_loc`, and the diagnostic names the instance that the position gives to a generic
enum, as for a `Static` call (7.3). A static of the name does not change it, because a
static is a value only in a call. On a type that is no enum, the error is the error of
another pass (CE2105, CE2007, CE2008), and the walk of the body ends at the hole
(`AfterAnError`, 7.9). The dump prints the member (`<hole: MemberAccess, error: CE2045 |
..., member: Sign.Nope>`). The error hole of a bare call with
written type arguments on a type name (`Pair@(i32, i32)(1, 2)`, the `Call` hole of CE6102)
is [CE6102](../error-catalog.md#ce6102) at the hole: `typecheck` reports it. Its
help names the construction as the source writes it (`let Pair@(i32, i32) v = Pair(1, 2)`),
from the text of the hole. The hole of written type arguments after a type or a value and a
dot (`xs.get@(i32)(0)`, `Vec.at@(i32)(1)`, `Sign.Plus@(i32)(1)`) carries `call`, the call or
the construction with no type arguments, and `type_args_loc`. Lowering sets both.
`typecheck` reports CE6102 at `type_args_loc` and then types `call`, so the later faults of
the call are reported too, and the hole answers what `call` answers. A struct construction
behind an alias with written type arguments (`geo.Box@(i32)(1)`) has no `call`: it is the
hole of the form with no alias, CE6102 at the hole, and its help names the construction with
the alias (`let geo.Box@(i32) v = geo.Box(1)`). At the end of an analysis with no error, an
error hole whose code no diagnostic reported is an internal error, CE0000
(`check_error_holes`). The error hole of a name with no declaration, of a jump outside a
loop and of a `self` in a static is the error of a pass before `typecheck`
(`REPORTED_BEFORE`, `visit/results.py`): when that error is reported, the hole has no answer
and the walk of the body goes on, so the later faults of the body are reported too (a CE2002
after a CE1001); the body goes on to `lift` and `borrow` as a body with an error (7.9), and
the hole is unknown there. The error hole of a named argument is
[CE6104](../error-catalog.md#ce6104) at the hole, with its `named`, and the hole of a name
that a namespace does not hold is [CE2008](../error-catalog.md#ce2008) at the call, with the
closest name of the namespace as a help (`reject_unknown_namespace_call`). When that call
names an argument too (`m.missing(a: 2)`), the hole has both codes, the `member` and the
`named`, and `typecheck` reports CE2008 and then CE6104, in that order. The collect
pass reports CE0134 to the program and not to the reporter of the unit, so the hole of a
`self` in a static walks on with no count of the unit (`REPORTED_TO_THE_PROGRAM`); the check
of the error holes at the end of the analysis still holds it. An error of the construct
around the hole can come first, and the hole accepts its code too: in a constant or a `var`
initializer the constant evaluator refuses the first node that is not constant (CE0108), and
the borrow of a slice in a `let peek` is refused as a borrow of a temporary (CE2404). A new
case of this kind is added with its fixture (`tests/ir/shir/error_holes/`). So an error hole
can never hide a fault in a correct program: when lowering
and `typecheck` disagree, the compile stops loudly. Lowering and `typecheck` also read ONE
answer for a name behind a namespace: lowering resolves it (`DeclLookup.member_kind`), and
`typecheck` reads the SHIR node and does not resolve the name a second time.

`marker` is the WRITTEN call-site mode (`nom s`, `poke n`), or `None`, and `marker_loc` is
the span of the written marker (a `peek x` and a `poke x` from the marker, and a whole bloom
`xs...`), where a diagnostic of the marker stands. The RESOLVED convention is `typecheck`'s: an
unmarked argument in a consuming position (constructor, container insert, array element)
resolves to `Owned` with no marker. At a call of a declared parameter, the one argument
check (`passes/types/arguments.py`) resolves the convention of each argument from the
declared mode. A `peek x` or a `poke x` argument is a borrow of the type of `x`, so a wrong
or a missing `peek`/`poke` marker is an argument type mismatch, and a `poke` argument for a
`peek` parameter is a safe downgrade that resolves to `InGuaranteed`. A `nom` changes no
type, and [CE2427](../error-catalog.md#ce2427) compares it against the declared parameter
in `typecheck`. The one argument of `print` and `println` is read, so it is `Guaranteed`. A
marked field take in a call argument (`take(nom w.inner)`) is an `Arg` with an `Owned`
marker on a `Field`; in a `let` or a `return` it is `Take`. A struct or a variant
construction is a consuming position, and its arguments are `Arg`s too, so the written
marker of `Result.Ok(nom s)` stays in SHIR. Lowering records the written shape of a
`Take`: that the place is one step off a name that the body owns is a rule of `borrow`. In
the same way, `peek x` and `poke x` are the `marker` of an `Arg` in a call argument, and a
`Borrow` in every other position (a tuple part, an operand). The value of a reference `let`
(`let poke T x = place`) is a `Borrow` too, from the same lowering. A `Borrow` that is not
legal in its position is refused by `typecheck`, not by lowering: its arm answers the
reference type `peek T` or `poke T`, and the position refuses it as any other type that it
does not take (a `let` of a `T`, an operand). An `Interp` hole takes it and prints the `T`.

`StructInit` and `EnumInit` name the declaration, because the binding table knows it at
lowering: the written name, with its alias (`geo.Vec`), as a pattern names an enum. The
instance of a generic struct or enum is `typecheck`'s answer (7.3). Named struct
construction is all-or-nothing, so lowering puts named fields into declaration order and
`fields` is always positional. It reads the field names from the struct declaration, not
from a type. Reordering must not reorder EVALUATION: `written_order` gives the positions
of `fields` in the WRITTEN order, and SHIR-to-SLIR lowering evaluates each field
expression into a temp in that order, then builds the aggregate in declaration order. SHIR
has no temp, so the rule holds in every expression position: a `while` condition, an
operand of `and`, a lambda body.

A named construction whose names are not the declared fields (an unknown, a repeated or a
missing name), or whose name has no struct declaration, has an error. Lowering keeps it as
written: `fields` in the written order, `written_order` the identity, and `names` the
written name of each field. `typecheck` reports the fault (CE2080, CE2081, CE2082) from
`names`. In every other construction `names` is `None`.

`decl_loc` is where a diagnostic of the written type points: the written type name of a
bare construction (`Vec`), and the whole construction behind an alias (`geo.Vec(1, 2)`).
`named` is true for every named
construction, also when `names` is `None`: a field that does not fit is
[CE2083](../error-catalog.md#ce2083) in a named construction and
[CE2028](../error-catalog.md#ce2028) in a positional one, and `written_order` cannot tell
the two apart when the source writes the fields in the declaration order. Lowering sets
both fields from the source; no pass fills them.

A bare call `S(...)` whose name the `scope` pass resolves to a function is a
`StructInit` too when `S` is a struct, the unit declares no concrete function `S`, and no
generic function `S` is in the scope of the unit, its own or an imported one: the struct
takes the call only before a CONCRETE function of another unit (#1076). The rungs, in
order: a concrete function of the unit, then a
generic function of the scope (`GenericFunctionTable.lookup`), then the struct. Lowering
asks `DeclLookup.constructs_struct`, which reads the generic function table and
`name_ladder.call_constructs_struct`, the answer that the early passes also read. Each
other call stays a `Call`.

`T.m(...)` and the bare `T.m` on a type name are an `EnumInit` when the enum declaration of
`T` has the variant `m`; else `T.m(...)` is a `Static` call (#542). `decl_loc` is the span
of the written type path before the dot (`Sign`, `geo.Hidden`), where a diagnostic of the
type points (the CE3005 of a private enum behind an alias). Lowering sets it from the
source; no pass fills it. A member `ns.m` behind
an alias is a `ConstRef`, a `StorageRef` or a `GlobalRef`, by what the namespace holds.
A C global of an `unsafe external` block is a `GlobalRef` with the written name and its
alias (`libc.environ`), as a C function is (`libc.abs`). A read and a write of it are the
same node; `typecheck` refuses the write (CE5016). SLIR lowering makes the read the place
`Global` of 8.4. A type and a name that the namespace
does not hold stay holes.
`from([...])` and `new()` are an `ArrayInit` of the kind `Dynamic`, never a `Call`. The two
have the same runs when `from([])` is empty, so `Dynamic.new` keeps the written form:
the error of an empty array whose position gives no type names it
([CE2111](../error-catalog.md#ce2111)). The element type of an empty array is the type
row of the `ArrayInit` (#544): no other row holds it.

**A readable value inside a body.** `typecheck` needs the value of some sub-expressions
that the compiler can read: a divisor and a shift count, the operands of an overflow fold,
the count of an array run, a range bound, a constant index. The value depends on the TYPE
of the position: the overflow nest is read at the type of its left operand, a divisor at
the type of the dividend, an index or a count at `i32`. `~255` is 0 as a `u8` and -256 as
an `i64`; a `>>` of an unsigned value and a `u64` above the `i64` maximum also differ. Only
`typecheck` knows that type, so `typecheck` reads the value, and lowering records none.

`typecheck` FOLDS a readable SHIR sub-expression at the type of its position: a `Lit`, a
`ConstRef` (its value from the constant table, 9.5, behind an alias too), a `Unary`, a
`Binary`, a `Cast`, an `Index` of a fixed array literal, a `Range` and an `Interp` of such
parts. Any other node makes the sub-expression unreadable: a local, a `var`, a call, a
field read, any other construction, a `Borrow`, a `Take`, a `Try`, a `Slice`, a `Lambda` or
a hole. The fold is not a second evaluator: it has no arithmetic of its own. The integer
operator semantics have ONE home, a kernel of pure functions over an operator, its values
and a type, which the AST constant evaluator and the fold both call. The fold has its own
totality gate over the SHIR expression nodes, and the kernel keeps the gate of the integer
operator semantics.

The fold is `Folder.read(node, type)` in `passes/types/fold.py`, with the table `FOLDS` of
its arms and the set `UNREADABLE` (gate: `tests/unit/test_typeck_fold_is_total.py`). It
answers the values of the constant evaluator, a `ScalarConstant` or an `AggregateConstant`,
or a `RangePlan` for a `Range`. It answers nothing when the sub-expression is not readable
or has no value, for example a division by zero. A literal takes the type of its position,
else its default (`int_literal_default`). An operation that leaves its type has no value:
the fold records it with its node (`Folder.overflows`), so the check of the position
reports it there. The value of a `ConstRef` comes from a reader that the pass gives: the
constant table, through the AST constant evaluator (9.5). The target of a `Cast` comes from
a reader of written types that the pass gives too, so the check of a template reads `T` at
its opaque type (4.3).

**An operator in `typecheck`.** The arm of an operator takes the type of its position, as
every expression arm does, and gives that type to each operand that has the type of the
operation: both operands of `+ - * / % & | ^`, the value of a shift, and the operand of
`-` and `~`. Only a literal and an operator take it. A number literal that gets no type
from its position takes the type of the other operand, which is checked first. A
comparison, `and`, `or`, `xor` and `not` answer a `bool`. Each operand of `and`, `or`,
`xor` and `not` is a condition at the type `bool`, as the condition of an `If` and of a
`Loop` with a `Cond` source is. A negated literal is one value: the arm of the negation
types the literal with its sign, so `-128` is an `i8`, and the dispatch writes the type
row of the literal and of the negation. Each operation that the overflow rule checks
([CE2077](../error-catalog.md#ce2077)) asks the fold for its own value, at its own type and
after its operands, and reports the overflow that the fold records at its own node. The
fold keeps the value of each node for each type, so a nest is folded one time. A node
whose own rule reports an error answers no type, so the node around it reports nothing
more.

**`expect(msg)` keeps its lazy message.** The message is evaluated only when the call
fails, as the message of an `Assert` is. A `Builtin` call with an operand that is
evaluated first cannot keep this. So SHIR-to-SLIR lowering lowers `expect` as it lowers
`Assert` (8.9): `Discriminant`, `SwitchInt`, and the message on the failing edge before the
exit. `expect` is not a row of the `Result`/`Maybe` method family (9.7).

**A lambda body.** The body of a `Lambda` is a block of the enclosing `ShirBody`, lowered
where the lambda stands: its parameters and its locals take ids from the counter of that
body, as the scope pass gives them (7.1), and the body lists them. An expression body
`|x| e` is a block of one `Return(e)`, and `expr_body` is true. The written shape is syntax
that two answers need: the typecheck pass infers the return type from an expression body
and never from a block body, and a lambda with a channel returns the value of an
expression body in `Result.Ok`, where a block body spells both constructors
(`closures.md`, section 2).

A native variadic call is NOT collapsed here. Which parameter is `...T` is a fact about
the callee, and `typecheck` resolves the callee. So the trailing arguments stay a flat list
in SHIR, and SHIR-to-SLIR lowering folds them into one synthesized owned array.

**The variadic tail.** `typecheck` checks each value of the tail at the element type
`T` of `...T`, in the one argument check (`check_arguments`, with a tail parameter), and
writes its argument row. `borrow` reads each value of the tail as an `Owned` argument:
it moves into the array. SLIR lowering makes one temporary `T[]` local for each call, with
ONE `Aggregate(AggArray)` of the values in the written order (8.7), and passes it with
the convention of the tail parameter, `Guaranteed`: the caller owns the array (the tail
row, below). An empty tail is the empty array `{0, 0, null}`, the
`from([])` of 8.9. A bloom `arr...` makes no temporary: it lends its source (below), and a
bloom into a parameter that is not variadic stays
[CE0120](../error-catalog.md#ce0120). The same arm serves a call
behind an alias. A generic function has no variadic tail: the collect pass refuses it
([CE0114](../error-catalog.md#ce0114)).

**The tail row.** Which arguments are the tail is a fact of the callee row:
`ResolvedCall.tail` is a `Tail(position, ty, convention)`. `position` is the index of the
first argument of the tail (the count of the fixed parameters), `ty` is the type `T[]` of
the tail parameter, and `convention` is the convention of the tail parameter. The tail
parameter has no `nom` (a consuming variadic `nom ...T` is not designed,
`borrow-model.md` section 11), so it is `Guaranteed`, as every other parameter with no
mode: in the callee the tail is a borrow, and a consuming use of it is CE2411. So the CALLER owns the temporary array: each value of the tail moves into it, the
call borrows it, and it drops at the end of the statement. `typecheck` writes the row, and SLIR lowering reads it.
A call with no tail row has one operand for each argument. A bloom is the one value of the
tail: a bloom after a value of the tail is CE0120, and so is a bloom of a value that is no
name.

**A function value of a variadic function** is [CE2093](../error-catalog.md#ce2093) at the
name, with the reason "a variadic function has no function type". No function type
describes its call: with `let fn(i32[]) -> i32 f = sum`, the call `f(xs)` would free the
array two times, because the callee owns the tail and the caller drops `xs` too; with `let
fn(i32, i32) -> i32 f = sum`, the call would read two integers as an array descriptor.

`typecheck` gives the tail of a free function, bare or behind an alias, through
`variadic_tail` (`passes/types/visit/variadic_tails.py`), and the one argument check takes
it (`check_arguments(..., tail=)`): a value that does not fit is CE2006 at the value, with
the index of the argument and the element type, and a bloom is CE2006 at the whole
`xs...` with the type `T[]`. A `nom` marker on a value of the tail is inert.
The target `GlobalRef` of the call answers the declared signature, with the tail as its
parameter `T[]`. `borrow` reads the `Owned` row of each value as a consuming use, so a
field of a struct is CE2411 there. SLIR lowering makes the temporary in
`slir/lower_variadic.py`. The callee drops nothing of its tail.

**A bloom lends its source.** A bloom `arr...` BORROWS its source, for every tail. The one
argument check gives the bloom the
`Guaranteed` convention (`_check_tail`, `passes/types/arguments.py`), `borrow` reads it as
a shared borrow and no consuming use, and SLIR lowering passes the place of the source
itself as the tail operand, with no temporary (`tail_argument`, `slir/lower_variadic.py`).
So the source stays readable after `count(xs...)`, a parameter with no `nom` and the `args`
of `main` can be bloomed, and the caller drops the source at its scope exit. A temporary
that copies the descriptor and drops would free the array two times.

### 7.5 Statements

| Node | Fields |
|---|---|
| `Assign` | `target: Expr`, `value: Expr`, `is_init: bool`; `Let` and `Rebind` collapse here |
| `Destructure` | `targets: [LocalId \| Place \| Discard \| Nested]`, `value: Expr`; `let (a, b) = v`, `Nested(targets, loc: Span)` for `let ((a, b), c) = v`, and `Place(target: Expr)` for each place of a tuple rebind `(a, b) := v`. `Nested.loc` is the span of the nested target, where a diagnostic of its level points |
| `ExprStmt` | `value: Expr` |
| `Return` | `value: Expr` |
| `If` | `cond: Expr`, `then: ShirBlock`, `otherwise: ShirBlock \| None` |
| `Loop` | `source: LoopSource`, `body: ShirBlock`; the walk kind is `typecheck`'s (7.7) |
| `Match` | `scrutinee: Expr`, `arms: [Arm]`, `consumes: bool`; `match nom r:` |
| `Assert` | `cond: Expr`, `message: Expr \| None` |
| `Break` / `Continue` | none |
| `Expand` | `binder: LocalId`, `pack: str`, `body: ShirBlock`; a template check body only (4.5) |
| `Hole` | the fields of 7.4; a hole is in the statement union too (a `break` or a `continue` outside a loop) |

```
LoopSource = Cond(cond: Expr)                                              # `while`
           | Items(iterable: Expr, binder: LocalId | Discard, by: Bare | Ref(BorrowMode, loc))
                                                                           # `foreach`
```

`typecheck` reports CE2423 for a `Ref` binder over a range after the check of the range, and
does not walk the body of that loop.

`LoopSource` is what the SOURCE says: a condition, or an iterable with its binder and the
binder's written mode. The binder `_` is `Discard`, and `peek _` keeps its mode. The
`loc` of a `Ref` is the span of the written marker (`poke` in `foreach(poke q in ...)`),
where [CE2423](../error-catalog.md#ce2423) points for a range, whose values have no
storage; a `Ref` of a pattern binding has no `loc` (`None`). A type
written on a plain binder is the `declared` type of its local. A type written on a `??`
binder names the value that the `let` at the top of the body unwraps, so it is the
`declared` type of the local of that `let`. Which WALK the iterable gets is `typecheck`'s answer
(7.7), and it holds no operand of its own.

`is_init` carries the one semantic difference between `Let` and `Rebind`: a rebind
RE-INITIALIZES: the local holds a value again after a move, for the check of a move on SLIR. A reference binding (`let poke T x = place`) is
an `Assign` with `is_init` whose value is a `Borrow`, and its local has the reference type.
A tuple rebind `(a, b) := v` is ONE `Destructure` whose targets are `Place`s:
`Destructure([Place(a), Place(b)], v)`. The AST builder splits it into a destructure of `v`
into hidden binders and one rebind per place; lowering joins the split again, so the
hidden binders are no locals of the body. The type of a `Place` target is the type of its
place, as the type of a `let` target is its written type, so a literal on the right side
takes the type of its place. The order is the rule of the source: the right side first,
then each place from left to right, and each rebind frees the old value of its place
(4.6). SHIR-to-SLIR lowering makes the temps of that order, as it makes the temps of the
written order of a struct construction.

**The path predicate.** Where the path through a statement goes is ONE predicate over
SHIR, `semantics/shir/paths.py`, with a rule for each statement class (gate:
`tests/unit/test_shir_paths_are_total.py`). `typecheck` reads it for a statement after
one that ends the path ([CE0140](../error-catalog.md#ce0140)) and for a body that answers
a value or a `Result` and can reach its end with no `return`
([CE0107](../error-catalog.md#ce0107)); `borrow` reads it at a join. A `Return` leaves the
function. With `leaves_round`, a `Break` and a `Continue` leave the round of their loop,
which is the question of a join in a loop body and of a dead statement (CE0140). The
fall-off rule (CE0107) does not ask it: a `Break` is no `Return`. An `If` ends the path when it has an
`otherwise` and each of its blocks ends it. A `Loop` can run zero times or break, so it
does not end the path, except a `Cond` loop whose condition is the literal `true` and whose
body holds no `Break` that leaves it (a `Break` in a nested `Loop` or in a lambda body does
not count); SLIR lowering ends the exit block of that loop in `Unreachable`. An `Assert`, an `Expand` and every other statement go on to the
next, except an `ExprStmt` that is a call of a `!` function: the callee rows of the body
(`calls`, the `TypeckResults`) say that it never returns, and it ends the path as a `Return`
does (docs/design/never-return.md). A statement after a `Break` or a `Continue` of its block is dead too, and so is a
statement after the error hole of a `break` or a `continue` outside a loop (CE1003, then
CE0140). Two statements
of two copies of an unrolled `expand` were not written one after the other, so the one does
not make the other dead (`ExpandCopies.holding`, 7.2). A `Match` ends the path when it has
an arm and each arm ends it. A match whose arms miss a value
([CE2040](../error-catalog.md#ce2040), [CE2074](../error-catalog.md#ce2074)) has no answer,
because the arm that the author adds decides its path (#886): the statement after it is not
dead, and it gives the body no CE0107. So the dead-statement rule gives the predicate the set
of these matches of the body (`uncovered`), and a match of the set does not end the path. The
fall-off rule and `borrow` give no set: the fall-off rule takes the match as one that ends the
path, and `borrow`, which walks a body with an error too (7.9), joins the arms that the match
has. The two path rules read no type: `typecheck` runs them on the SHIR body after a walk
that reaches its end, on a template as it is written and not on a copy of it, and it reads
every block of the body.

`Destructure` stays one statement, because its ownership is not that of a field read: it
OWNS from an owned value and BORROWS from a borrow (`tuples.md`). `borrow` decides which,
and SLIR lowering writes the field moves or the field views.

`Assert` keeps its message as an expression, because the message is evaluated only when
the condition fails (`assert.md`). It holds no file name: SLIR lowering names the file of
the body in the position of the trap (8.8).

### 7.6 `Callee`: a closed set

```
Callee = Free(decl: DeclId)
       | Method(recv: Expr, decl: DeclId, receiver: Convention)  # extension or perk impl
       | Static(ty: Type, decl: DeclId)          # a user static: Vec.at(3, 4)
       | Builtin(recv: Expr, method: BuiltinMethod)
       | BuiltinStatic(ty: Type, method: BuiltinMethod)   # List.new, f64.from_bits, string.from_bytes
       | Conversion(decl: DeclId)                # `e as B`, and `??` across two error types
       | Extern(decl: DeclId, symbol: str)    # a C function: libc.snprintf
       | Intrinsic(name: str)
       | Indirect(value: Expr, field: str?)      # a closure, a fn-typed local, or a fn-typed field of `value`
```

This is the closed `CalleeKind` of `param_modes.py` read as an answer, with two
differences. `Constructor` and `Container` are not callees here: a construction is a
`StructInit` or an `EnumInit`, and a container method is a `Builtin`. `Conversion`,
`Intrinsic` and `BuiltinStatic` are named, because each has a lowering of its own. The
mode table of `param_modes.py` is read per variant. Three AST call nodes collapse
into one, and **which kind of callee it is has already been decided by `typecheck`**,
which records it in `TypeckResults` against the call's `shir_id` (7.3). The `Call` node
carries only the syntactic `CallTarget` of 7.4.

A `BuiltinStatic` callee is a static of `BUILTIN_STATICS` (`semantics/statics.py`). The
statics of a primitive type name (`f64.from_bits`, `f32.from_bits`, `string.from_bytes`)
are the rows of `PRIMITIVE_STATICS` (`calls/dotcall.py`): one parameter each, with its mode
(`from_bytes` takes its `u8[]` with `nom`), and the type that it answers (a row with an
`error` answers the `Result` of the two: `from_bytes` answers `string | Utf8Error`). `method` is the
row of the family of `ty` (`primitive` for a float, `string` for `string`). A static of a
built-in container (`List.new`, `List.with_capacity`, `HashMap.new`, `Own.alloc`) is the
same row: `ty` is the instance that the call builds, which its position gives, and
`method` is the row of the family of the container (`CONTAINER_STATIC_FAMILIES`).

An `Extern` callee is a C function of an `unsafe external` block, which a call names behind
the alias of its block (`libc.snprintf`). `decl` names the written name, and `symbol` is
the link name of the declaration (`ExternalSig.link_name`). It is the
`CalleeKind.FFI_EXTERN` of `param_modes.py`: a declared parameter has the convention of its
declared mode (a `poke u8[]` is `Inout`), and each value of the variadic tail of a
`var_arg` extern is `Guaranteed`. A `nom` marker
on an argument is not compared with the mode: C takes nothing from Sushi. A value in the
tail is a number, a `bool`, a `string` or a `ptr`; a value that C cannot hold as itself is
[CE5005](../error-catalog.md#ce5005) at the argument. The call yields the declared return
type, with no channel, and the row carries the declaring unit of the block.

**The `ptr` world at a call.** A `ptr` is a plain scalar: a `Copy`
operand that never drops. A `Maybe@(ptr)` and a `Maybe@(string)` parameter or return is a
plain `Maybe` operand. A `string` return is a fresh value that owns (`ADOPT`, 7.9). A `ptr`
value in the tail of a `var_arg` extern is a `Guaranteed` scalar. `errno()` is an
intrinsic with no operand that answers an `i32`; a unit that declares no `unsafe external`
block cannot call it ([CE5014](../error-catalog.md#ce5014)). A method of a `ptr` that is
not a `foreign_ptr` method is [CE5011](../error-catalog.md#ce5011). A `foreign_ptr` method
is a `Builtin` callee: each argument has the type of its row in `FOREIGN_PTR_METHODS`
(`semantics/foreign_memory.py`), with the convention `Guaranteed`; a wrong count is
[CE2009](../error-catalog.md#ce2009) and a wrong type [CE2006](../error-catalog.md#ce2006).
The call yields the answer of its row, and `load_ptr` yields the interned
`Maybe@(ptr)`. An extern variable behind the alias of its block (`libc.optind`) is a
`GlobalRef` whose answer is the declared type of the variable, and whose global row is its
link name (8.4). A write of one is [CE5016](../error-catalog.md#ce5016) at the target, and the
value is then checked at no type. The boundary rules are those of 8.6.

`BuiltinMethod` names a row of `METHOD_TYPE_REGISTRY`, so the iterator adapters, `or_err`,
`map_err`, the container methods and the string methods are one variant. The row of a
call in `TypeckResults` carries the declaring unit of an extension beside the `Method`
callee (`ResolvedCall.unit`, 7.3), because two units' private extensions of one name link
side by side (`extension-visibility.md`, C5). The row of a `Free` callee carries the
declaring unit of the function too, and SLIR lowering makes the symbol of the `Direct`
callee from it (8.6).

The `decl` of a `Method` and of a `Static` callee is the id of the written name
`<type>.<method>` (`DeclNames.refer`), with the type as `display_type` spells it: the name
that lowering gives the body of the method. The type of the receiver (its type row, or
`Static.ty`), the method of the written name and `ResolvedCall.unit` give the symbol of the
method (`method_symbol`, 8.6). The `receiver` of a `Method` is the
convention of its receiver: the declared mode of `self` (no mode is `Guaranteed`, `peek
self` is `InGuaranteed`, `poke self` is `Inout`, `nom self` is `Owned`). It is a fact of
the callee row and not a row of `TypeckResults`, as `BuiltinMethod.nom_self` is (8.3). A
`Static` has no receiver.

An `Indirect` callee takes the conventions of its arguments from the parameter modes of the
function type of `value` (`CalleeKind.INDIRECT` of `param_modes.py`), and `typecheck`
writes them as convention rows, as for a `Free` callee (8.6). A call through a field of a
function type (`h.run(1)`) has a `Dotted` target and no `Field` node, so `value` is the
receiver and `field` is the name of the field; the field index row of the `Call` gives its
position. A named function used as a value has the callee row `Free` keyed by its
`GlobalRef`, so that SLIR lowering makes the symbol as for a call.

A call of a perk implementation method is a `Method` callee too: there is no callee kind of
its own. Its symbol is the perk symbol of `extension_symbol`
(`semantics/generics/name_mangling.py`). In an instance the type of the receiver is
concrete (9.1), so the call names one implementation. A contract call (`x.hash()`,
`x.eq(y)`, `x.compare(y)`, `x.to_str()`) is the `Builtin` callee of its family
(`derived_hash`, `array_hash`, `contract`), and SLIR lowering makes it a contract
intrinsic (8.6), as it makes `x.clone()` the rvalue `Clone`. An override of `Hashable`,
`Eq`, `Ord` or `Display` is a perk rung answer at a written call, and each contract seam
takes the implementation first (terminal).

The emitter reads the answer: one row of `CALL_EMITTERS` (`backend/slir/emit.py`) for
each callee kind, and no decision at emit time.

### 7.7 `LoopKind`

The walk of a loop is one answer of `typecheck`, and nothing after it decides the walk again.

```
LoopKind = While
         | CountedRange
         | Cursor
         | HashMapCursor(view: Keys | Values | Entries | Pairs)
         | Protocol(next: ResolvedCall, item: Type)
         | IteratorValue
```

`typecheck` picks the variant, once, with the types it already has, and records it in
`TypeckResults` against the loop's `shir_id` (7.3). A `LoopKind` carries NO operand: the
condition, the iterable, the binder and its mode are on the `Loop` node's `LoopSource`
(7.5), because the source says them. The kind says what the iterable IS. Nothing
downstream matches on syntax or asks the receiver type again to find out which walk
applies.

- `While` is the kind of every `Cond` source.
- `CountedRange` is a range written as the iterable, with a bare binder or `_`; `reverse`
  is in the `Range`. The binder is an `i32` local. The `Range` has the type
  `Iterator@(i32)` and the row "no value". Each bound is an i32 position: a bound that is
  no number is CE2072, and a number of another type is CE2121. Readable bounds that go down
  are CE2125 (`semantics/ranges.py`). A `peek` or `poke` binder over a range is CE2423:
  only a `Cursor` and a `HashMapCursor` have items with an address. A `Range` in any other
  position is CE2122 and its bounds are checked too, except in a position that expects an
  `Iterator@(i32)`: there it is a value (the row "value"), an owned iterator (8.9).
- `Cursor` is a direct walk of contiguous elements: `xs.iter()` on `T[]`, `T[N]`,
  `List@(T)`, and a slice. `foreach(poke r in xs.iter())` is `Cursor` over an `Items`
  source with `by: Ref(Poke)`.
- `HashMapCursor` is a direct walk of one HashMap view.
- `Protocol` walks a type that carries `next()` answering `Maybe@(T)`, such as
  `Lines@(R)`. The `next()` callee is in `TypeckResults`, as a `ResolvedCall` (7.3): a
  `Method` whose `recv` is the iterable, with the convention of the declared `self`, and
  the declaring unit that the symbol needs (C5). `item` is the `T` of the `Maybe@(T)` that
  `next()` answers: the binder can be `_` or have a written type, so no other row holds it.
- `IteratorValue` walks an `Iterator@(T)` value through its `next_fn`.

A `while(true)` loop is a `Cond` source with a constant condition. A `foreach(x?? in ...)` reaches
lowering already desugared by the AST builder: a hidden binder, and a `let` with `??` at
the top of the body.

The iterator of a `Protocol` or an `IteratorValue` walk has no SHIR local. The `next()`
callee is the `Protocol` answer, keyed by the loop's `shir_id`, and SHIR-to-SLIR lowering
makes the SLIR local that holds the iterator. An iterable of any other type is CE2033, and
an iterable that names nothing gives the error of the unknown name; in both cases the loop
has no kind, and the body does not reach `borrow` (7.9). No pass before it names that local:
`borrow` keys its facts on the loop's `shir_id`.

Whether a `Protocol` or an `IteratorValue` walk takes its iterator or walks it in place,
through a `poke` root, is NOT here: it is a borrow fact (4.4), in `OwnershipResults` (7.9).
The item mode, owned or lent, follows from the type (`IteratorType.peeks`).

### 7.8 Patterns

```
Pattern = Wildcard
        | Literal(value: Constant, written: str)            # an integer, a byte or a string
        | IntRange(low: RangeBound, high: RangeBound, inclusive: bool)   # 0x80..=0x8f
        | Variant(decl: DeclId, variant: str, items: [Pattern | PatBinding],
                  enum_loc: Span, variant_loc: Span)
        | Tuple(elements: [Pattern | PatBinding])
        | Own(inner: Pattern | PatBinding)       # Own(poke h) -- unwraps Own@(T)
        | Or(alternatives: [Pattern | PatBinding])   # 1 | 2 -- two or more, same bindings

PatBinding = (local: LocalId, by: Bare | Ref(BorrowMode, loc) | Nom)

RangeBound = (value: Constant, written: str, loc: Span)

Arm = (pattern: Pattern, body: ShirBlock)
```

A payload binding is required, and `_` discards (it lowers to `Wildcard`). A binding has
three modes (`borrow-model.md` §10b): `Bare` is a shallow read-only view, `Ref` points into
the payload, and `Nom` takes it, which needs a scrutinee the match owns: a
temporary, or `Match.consumes`. `consumes` is the written `match nom r:`; whether the match
owns a temporary scrutinee is an answer of `borrow`. A bare name in a pattern is a
`PatBinding` with the mode `Bare`. The mode of `Own(poke h)` is in the `PatBinding` that
`Own` holds, and the `loc` of its `Ref` is the span of `poke h`, where a diagnostic about
the reference points; the `Ref` of any other binder of a pattern has no `loc`. Two
alternatives of `|` that bind one name bind one local. An arm body that the source writes
as one expression is a block of one `ExprStmt`.

An INTEGER scrutinee and a STRING scrutinee use `Literal` arms; the kinds never mix
([CE2076](../error-catalog.md#ce2076)), and that is checked on SHIR. `IntRange` is an
INTEGER pattern only: the AST's `RangePattern` (`a..b` or `a..=b`) lowers to its written
bounds and `inclusive`. Each bound is a `RangeBound` with its span: a bound that does not fit
the type ([CE2073](../error-catalog.md#ce2073)) and a string bound
([CE2072](../error-catalog.md#ce2072)) are errors at that bound, as `marker_loc` (7.4) gives
the span of a written marker. A `Literal` and a `RangeBound` keep the source text (`written`:
`0x1FF`, `0x1_00`, `'a'`, `a'/'`), and every diagnostic and note that quotes a pattern quotes
that text. Lowering fills it from the source, and no pass fills it later, so it
is no answer of a pass. The value comes from `value`, never from the text; the dump
prints the value. Lowering has no types, so `typecheck` reads the bounds as values
of the type at the position: `0..10` matches 0 to 9, and `0x80..=0xff` on an i8 matches -128
to -1. A `Literal` integer is a value of that type in the same way.
**A pattern value has no `TypeckResults` row.** `typecheck` and SLIR lowering
both ask the one pure function in `semantics/integer_patterns.py` (`literal_value`,
`pattern_interval`). It reads the written constant of the SHIR pattern and the type of the
scrutinee, which is a row already. An integer literal in a body has a value row (8.5),
because its value depends on a context that lowering does not know; the type of the
scrutinee is known to both readers. A bound is a
literal and not an expression, so lowering does not call the constant evaluator for it, and a
constant keeps its spelling (a radix, a byte). `Variant` names its enum by the written name,
the alias included: a name that is not an enum is an error of `typecheck`, not of lowering.
`Tuple` mirrors `TuplePattern`, `Own` mirrors `OwnPattern`, and `Or` mirrors `OrPattern`:
it stands at the top of an arm and in every pattern position. Each alternative binds the
same locals, with the same types and the same mode ([CE2126](../error-catalog.md#ce2126)),
so one binding list serves the arm whatever alternative matched. `Variant` keeps the span
of the written enum name (`enum_loc`) and of the written variant name (`variant_loc`), where
a diagnostic of that name points: [CE2107](../error-catalog.md#ce2107),
[CE2001](../error-catalog.md#ce2001) and [CE3005](../error-catalog.md#ce3005) at the enum,
[CE2045](../error-catalog.md#ce2045) at the variant. Lowering fills them, and no pass fills
them later.

In `typecheck`, a match on an enum or a tuple writes `MatchFacts` with no integer type, and
checks each arm in the written order. Each alternative of the arm is a pattern at the type
of the scrutinee, and each item of a `Variant`, a `Tuple` and an `Own` is a pattern at the
type of its payload position. A `PatBinding` matches every value of its position. The
type row of the local of a binder is the type of its position with no `peek` or `poke`:
the mode is in the `PatBinding`, as the convention of a parameter holds its mode (4.1). The
alternatives of `|` that bind one name share one local, so the local gets one row, from the
first alternative, after CE2126 finds no difference. An arm whose pattern has an error
does not walk its body. After the last arm, the one checker reads the rows of the arms. A
scrutinee with an error (its own, CE2048, or an enum name that the unit lost) gives the
match no facts and no arm is read: the walk goes on after the match, so the faults of the
later statements are reported, and the body does not go on to the next stage.

### 7.9 What each pass reads and writes

| Pass | Runs on | Reads | Writes |
|---|---|---|---|
| `effects` | **AST**, whole-program | AST bodies | the `var`-change summary (7.1) |
| `scope` | **AST** | AST bodies | `Bindings` (7.1) |
| *lowering* | AST + `Bindings` | | `ShirBody` |
| `typecheck` | SHIR | `ShirBody` | `TypeckResults` (7.3) |
| `lift` | SHIR | `ShirBody`, `TypeckResults`, `Bindings` | `LiftResults` (9.8) |
| `borrow` | SHIR | `ShirBody`, `TypeckResults`, `LiftResults`, the `var`-change summary | `OwnershipResults` |
| *SLIR lowering* | SHIR | `ShirBody`, `TypeckResults`, `OwnershipResults`, the declaration (for the symbol and the return type); the verifier reads the function table (8.13) | `SlirFunction` (8.2) |

A template check body runs the same three SHIR passes, at opaque type arguments, and then
lowers to a check-only SLIR function (8.2): no code is made from it (4.3).

The arm of a generic call makes a late request directly, and the analyzer cuts the copy at
once (7.3). The callee row records the instance. The copy fixpoint (9.2) reads no row, and no
pass reads an AST stamp for a late instance.

`typecheck` keeps one flag for the body that it walks, `refused_before`. A node whose error a
pass before `typecheck` reported, or whose answer that error takes away, sets the flag, gets
no answer, and the walk goes on: a `??` in a bare body (CE0131 of `collect`), a call of a
method whose declaration `collect` refused, a construction of a name whose second
declaration `collect` refused (CE1005, CE0006), an error hole of `REPORTED_BEFORE` (7.4), a `match`
whose scrutinee has an error (7.8), and a name of a constant whose initializer has an error
(7.3). A body with the flag gets no completeness check (`check_answers`). It goes on to
`lift` and `borrow` as a body with an error of `typecheck` (see "A body with an error of
`typecheck`" below). The flag is a state of the walk of one body, not a row of
`TypeckResults`: no later stage reads it.

`OwnershipResults` is the second typed side table, and it obeys the four rules of 7.3:

| Decision | Keyed by |
|---|---|
| the `Ownership` of each consuming use (move, adopt, reject) | `shir_id` |
| the locals that are CONDITIONALLY moved | `LocalId`, one set for the body |
| whether a producer makes a LENT or an OWNED iterator | the producer's `shir_id` |
| whether a lent iterator's state goes to the heap, because the iterator leaves through a `peek` return | the producer's or adapter's `shir_id` |
| whether a loop walks its iterator in place | the loop's `shir_id` |
| the loans of a view (`Loan`): each owner, and the place under it, through each view that it reads out of (`loan_closure`) | the `LocalId` of the local that holds the view |

**The end of a region.** `borrow` writes no last use and no end of a region: no row holds
them. The SLIR lowering begins the region of a view at its write, over the places of its
`Loan` rows, and the check of a view on SLIR reads where the region ends from the liveness of
the view local (`slir/liveness.py`). An arm that always leaves the scope of a view (a
`return`, a `break`, a `continue`) has no later use of the view on its path, so a change of the
owner there is legal; a use after that change is CE2412. A loop that uses a view, and that
does not hold its `let`, reads the view again in the next round, so a change that can reach
the next round is CE2412, and `g.push(..)` and then `break`, in a walk of a view of `g`, is
legal when no statement after the loop uses the view (#1603).

**A source that is evaluated one time.** The source of a walk and of a counted loop runs one
time, before the first round. A round reads only a part of it (the liveness on SLIR sees it): the container of a direct walk, the place of a walk in place,
and what a lent iterator holds. A view that is in no such part is dead after the source, unless
the body or a later path reads it. Then the region ends before the header, on the path with
no round too. So `foreach(n in 0..v.len()): g.push(..)` is legal for a view `v` of `g` (#1604),
and so is `foreach(n in v.clone().iter()): g.push(..)` (#1612). The condition of a `while` runs
in each round, so a view in it is live for the whole loop.

Some values still read a part after their evaluation. A
field, an element, a slice and a `??` hold their base. The answer of a call with a `peek`
return holds its sources, and a call that answers a view or that reads through its receiver
holds the receiver. A lent iterator holds the receiver of its producer or its adapter, the second input of `zip` and
`chain`, and the delimiter of `split`. The clone of a lent iterator holds its receiver only for a
view of an owner that the clone reads (`clone_copies`, #1647). With `let peek y = it`, for a
parameter `it`, the clone in `foreach(w in y.clone()): it.next()` owns a copy of what `it` owns, so
`y` is not read after the header. Any other value is NEW and holds no part: the answer of a
call with an owned return, `.clone()`, a construction, an owned iterator, a text. The reason is
the consuming use: each part that goes into a new value is one, and `borrow` refuses the
consuming use of a view (CE2411), also for a capture of a lambda.

**One fact, one writer.** The walk in place and the iterator state are facts that
`typecheck` and `borrow` can both decide. Each of those facts is a question about
ownership, and `borrow` sees every input that `typecheck` sees. So `borrow` writes them, and
`typecheck` writes nothing about them. A `Cursor` walk needs no state, because its
`LoopKind` says so.

**A named exception: the declared type of a constant.** The record of a constant or a `var`
in the constant table (`ConstSig.const_type`) has two writers. `collect` writes the type as
the source writes it, and `typecheck` writes the resolved type there when it checks the
declaration (`_validate_constant`, `passes/types/constants.py`). The backend, the library
manifest and every pass after `typecheck` read the resolved type. The resolve step is in
`typecheck`; when it moves into `collect`, `collect` is the one writer.

`LiftResults` is the third typed side table, written by `lift` alone, under the same four
rules:

| Decision | Keyed by |
|---|---|
| the symbol of the lifted function | the `Lambda`'s `shir_id` |
| the environment layout: the captured locals, in slot order | the `Lambda`'s `shir_id` |

**`lift` rewrites nothing.** The `Lambda` node stays in the tree, its body is
checked where it stands by `typecheck` (its types are rows of the enclosing body's
`TypeckResults`) and by `borrow` (each capture is a consuming use of the captured local, at
the slots that `LiftResults` lists). SLIR lowering cuts one `SlirFunction` per `Lambda`
from the enclosing body's tables and builds the closure `Aggregate` from `LiftResults`
(8.9). So no pass rewrites SHIR after it is built, `TypeckResults` keeps one writer (7.3),
and a `shir_id` stays unique within one body.

**The tables in the code.** `OwnershipResults` is in `semantics/shir/ownership.py`, and
`LiftResults` is in `semantics/shir/lift.py`. `LoweredProgram` owns both, as it owns
`TypeckResults`: when lowering lists a body, it makes the three empty tables of the body
(`BodyTables`) and keeps them beside the body (`ownership_table_of`, `lift_table_of`). The
three tables share their shapes (`semantics/shir/side_table.py`): a second answer for one
key is an internal error, a copy of a table is refused, and a completeness check stops at
its first gap. `borrow` is the one writer of `OwnershipResults` (gate:
`tests/unit/test_result_tables_have_one_writer.py`), and `lift` is the one writer of
`LiftResults` (gate: `tests/unit/test_result_tables_have_one_writer.py`). The gates of the
three tables use one scan (`tests/unit/side_table_scan.py`).

The rows of `OwnershipResults`:

- The `Ownership` of a consuming use is the enum of `semantics/ownership.py`: `MOVE`,
  `ADOPT` or `REJECT`, the answer of `classify()`. SLIR lowering makes the operand from
  the row and the shape of the operand alone: `MOVE` gives `Move`; `ADOPT` on a place
  gives `Copy`; `ADOPT` on a fresh value gives `Move` of its temporary. By the table of
  `classify()`, a place that gets `ADOPT` holds a PLAIN value, or a `string` that is bound
  directly from a literal: such a string owns no heap and copies freely. Its local keeps
  its drop at each exit, and the emitter guards the drop of a string with the owned bit
  of the flags of the string, so that drop frees nothing. So the verifier refuses a `Copy` of an
  owning value into an `Owned` argument for every type except `string` (8.13). An
  initializer body is the one exception: there each value is new, so a `ConstRef` of an
  owning constant gets `ADOPT` too, and no rule above applies, because an initializer body
  never goes to SLIR (8.2). `REJECT` is an error of `borrow`, except at four positions.
  There it is a borrowed view with no error:
  - the value of an `Assign` with `is_init`: a let-borrow of the owner;
  - the value of an `Assign` that rebinds the local of such a `let` to a view of a part of
    its owners (rule S9 of `slices.md`): the new value begins a region of its own, and the
    old value is dead from the rebind on, so a change of an old owner that no later read
    of the old value reaches is legal (#1616). A
    place of a rebind form of a `Destructure` gets no such exception;
  - the value of a `Destructure`: in the `let` form each binder borrows its element (see
    "A destructure in `borrow`" below); a rebind form refuses each place of an owning
    element (CE2411), so with no error it copies plain elements alone;
  - the operand of a `Try` that reads through a borrowed owning wrapper: a local that holds a
    borrow (a parameter with no `nom`, a `let peek` or `let poke`, a let-borrow, a binder with
    no `nom`), a field, an element or a container get-out. The wrapper can be read directly,
    or through an `or_err`. With an `or_err`, the `REJECT` row is on the
    receiver of the `or_err` (8.3). The answer of a call with a `peek` return is a
    borrowed wrapper too, so the operand of a `Try` over it (at any depth of `??`) has a
    `REJECT` row.

  SLIR lowering gives a borrowed view a `Copy` of its place into a VIEW local (8.2). A view
  local owns nothing: no drop, no move and no `Owned` argument. The copy is shallow. It is
  safe, because a change of an owner before a later read of the view is CE2412 (the check
  of a view on SLIR, 8.6). A `REJECT` row at any other position of a body that `borrow`
  ended with no error is the internal error CE0157 of the completeness check. `ADOPT` never
  gives `Copy` of a fresh value: a fresh owning temporary would then be dropped twice.
  `ADOPT` on a value that is a VIEW (the answer of a call with a `peek` return, the
  payload of a `??` that reads through) gives `Copy` of its view temporary: a view local
  owns nothing, so it never moves. The key is the `shir_id`
  of the consumed node. A capture has no node in the body, so its
  row has the key of the capture type in 7.3: the `shir_id` of the `Lambda` and the
  `LocalId` of the captured local.
- A moved local has no row. SLIR lowering tracks the state of each owning local along
  its walk, from the `move` rows of the consuming uses, and on the straight line that
  state is exact (8.10, rule 3). A local gets a drop flag only where its state differs
  between the paths that meet at a join (8.10, rule 4). A use of a local after a move is
  the check of a move on SLIR (`slir/borrowck/moves.py`, 8.13), not a fact of `borrow`.
- LENT or OWNED (a bool, true for LENT) and the heap decision of a lent iterator (a bool)
  are rows by the `shir_id` of the producer call or the lazy-adapter call.
- The owners whose storage the clone of a lent iterator reads are a row by the `shir_id` of the
  clone (`loans_of` without `clone_copies`, `passes/borrow/loans.py`). They are the owners that a walk of the
  clone freezes. A clone that reads a temporary has no row.
- The walk in place is a bool by the `shir_id` of the `Loop`.
- The LOANS of a view are a row by the `LocalId` of the local that holds the view: each
  owner that the view reads, with the place under it (`loans_of`), through each view that
  it reads out of (`loan_closure`, ruling R1). `borrow` is its one writer
  (`record_loans`). Where the region of a view ends is no row: the lowering writes one
  `BeginBorrow` with the loans, and the check of a view on SLIR reads the liveness of the
  view local (8.6). A let-borrow freezes each owner to the LAST use of the view, and not to
  the exit of the scope of the view. When a later part of the statement of the last use
  changes an owner (the `Drop` of the old part of a write, which comes after its new value
  by rule 6 of 8.10; a `poke` argument after the argument that reads the view), the view is
  dead at that change, because no read of it comes after. A hole of an interpolation
  is no such use: the one `interp` call reads each hole when it joins the holes, after
  every hole ran (8.9). So a view in a hole and a change of its owner in a later hole of
  the same interpolation is a use after the change, CE2412 (the check of a view on SLIR,
  #1404). A store is a use of the `poke` reference that it goes
  through, and it comes after the value and after each index of its place; a call writes an
  `Inout` operand after every argument. So a change of the owner in one of them is CE2412
  (the check of a view on SLIR: the store and the `Inout` operand are uses of the address
  local, so its region is open at the change). A view that no `let` names (an element, a field, the
  answer of a get-out or of a call with a `peek` return) is a TEMPORARY view: it ends at
  the end of the expression that consumes it, the join of the interpolation that holds it
  as a hole, or the call that takes it as an argument or as its receiver. A change of one
  of its owners before that end is CE2412: the lowering holds the temporary in a view local
  with a region, and the check of a view on SLIR reports the change. An index, a slice and a repeat read their base or value again after the index,
  the bounds or the count, so a change or a move of an owner there is CE2412 for a view that
  a `let` names too (#1609). A binary operator, and the `eq` or
  `compare` that it calls, reads its left operand after the right operand ran too, so
  `h.s == change(poke h)` is CE2412. A left operand of a plain type is a copy that its
  position makes, so `n + bump(poke n)` is legal. `and` and `or` read two `bool` values, and
  their right operand joins the path that skips it. A `match` on a tuple literal builds no
  tuple, so it reads each part where it is, after the last part ran: a later part that changes
  an owner of an earlier part that owns, or that views what owns, is CE2412, and a move of a
  whole local is CE2401. A plain part is a copy at its position and has
  no check, also when it is read out of the answer of a call with a `peek` return, unless a
  `poke` binder writes it (`written_leaves`). `match nom` takes each part at its position. A view that reads through a binding or
  a reference, also as a source of a call with a `peek` return, is a use of that binding at
  the same end (the liveness of the view on SLIR, `slir/liveness.py`). So `"{ys[0]} {wipe(poke ys)}"` is
  CE2412, and `names.push("{names[0]}!")`
  and `xs.push(xs.get(0).realise("-"))` are legal: the join and `realise` (which answers
  an owned copy) end before `push` runs. An argument whose shared borrow already
  conflicts with a `poke` keeps its CE2407. A
  change of an owner after the last use and before the end of the scope is legal. A region
  that ends at the scope exit would refuse a correct program. SLIR lowering writes the
  `BeginBorrow` of the region from the `Loan` rows, and no end: the check of a view on
  SLIR reads the end from the liveness of the view (8.6). The
  writer is `write_loans` (`passes/borrow/view_rows.py`): the pass keeps the loans of each view
  (`keep_view`), and it writes the rows when the walk of the body ends with no error. In a loop,
  the first walk of a binder of a pattern or of a destructure, or of a reference, gives its loans.
  They name each view that the binder reads out of, and the lowering adds the loans that such a
  view has on each path into the header (8.10, rule 4). The loans of a later round would also hold
  a value that no path brings to the binder (#1687). A bare
  binder of an owning payload is a view too, and its rows hold the owners of its root. The
  pass finds no last use and no end of a view.
- The answer of a call of a function or a method with a `peek` return is a view too. Its
  owner set is the owner of each argument at a position of the source row of the call
  (7.3).
- A container get-out is a borrow, and it answers a view BY NAME: `get`, `first` and
  `last` of a `List`, `get` of a `HashMap` and `get` of an `Own`. The fact is ONE table
  row for each such method, `answers_view`, beside `METHOD_EFFECTS` in
  `semantics/method_effects.py`. `borrow` reads it: the answer of the call is a view, and
  its owner set is the receiver. SLIR lowering reads it: the destination of the call is a
  view local (8.2) in a region (8.6). The answer of a plain element is a plain copy, and it
  has no region. So a call answer that borrows is one rule with two sources of the owner
  set: the receiver of a get-out, and the source arguments of a `peek` return.
- A `peek` or `poke` binder of a pattern is an address local (8.2) with `Loan` rows, as
  a bare binder of an owning payload has: its owners are the owners of the scrutinee, and
  its region runs to its last use in the arm (the liveness on SLIR). It freezes its owners to its last
  use whatever the type of its payload (a change of the scrutinee after the
  last use in the arm is legal). The address local of a reference `let` has `Loan` rows
  too: its owner is the root of its place, and its region runs to its last use after the
  `let`, as the region of a view of a `let` does. So a change of the owner after the last use of the
  reference and before the end of its scope is legal. A reference into a
  constant has no owner: its row has an empty owner set.

`LiftResults` holds the symbol (a string) and the environment layout (the captured local
of each slot, in slot order), each by the `shir_id` of the `Lambda`. The capture mode is ONE
fact with one writer: the `Ownership` row of the capture in `OwnershipResults`, which
`borrow` writes. A copy for a plain value and a move for an owning one is the answer of
`owns_resource`, an ownership fact, so `lift` writes no mode. SLIR lowering reads that row
for the part of the closure: `MOVE` gives a `Move` of the captured local, and `ADOPT` a
`Copy` (8.9).

**What a consuming use is.** A consuming use is a value in a position that takes it over
(the closed set of `ownership-conventions.md` 3.1). SHIR shows the position, and the rule reads the
node and the answers of `typecheck` (`consuming_uses`, `semantics/shir/ownership_check.py`):

- the value of an `Assign` (a `let`, a rebind, a write of a field or an element) and the
  value of a `Destructure`;
- the value of a `Return`;
- an argument of a `Call` whose convention is `Owned`, and a bloom argument;
- each field of a `StructInit`, each payload of an `EnumInit`, each part of a
  `TupleInit`, and the value of each `Single` run of an `ArrayInit` (a repeated value is a
  borrow, and each slot takes its own copy);
- the scrutinee of a `Match` that consumes (`match nom r:`);
- the operand of a `Try`, and the operand of every `Cast`: a conversion takes it as
  `nom self`, and an identity cast moves it (a plain operand gets `ADOPT`). A borrow of an
  owning operand is [CE2411](../error-catalog.md#ce2411), and its help names
  `x.clone() as T`: "convert the copy" when the conversion row is a `Conversion`, else
  "cast the copy";
- the iterable of a `Loop` over an iterator value or a `next()` type that does not walk
  in place;
- each capture of a `Lambda`, from its environment layout in `LiftResults`.

The receiver of a built-in method that declares `nom self` is a consuming use too (`or_err`
and `map_err`, 8.3). Its convention is the answer of the receiver partition (8.3), and not a
row of `TypeckResults`: the answer is a fact of the callee row (`BuiltinMethod.nom_self`).
The `borrow` pass and SLIR lowering both read it through `receiver_convention`. The
receiver of a `Method` callee whose `receiver` is `Owned` (a `nom self` extension method) is
a consuming use, by the same fact of the callee row (7.6).

**The order of the three passes.** Each SHIR pass gives the next one each body that it
finished with no error, with the tables that `typecheck` read the body in: `typecheck`
gives it to `lift`, and `lift` gives it to `borrow`. An error in the header of a function
or a method (the type of a parameter, the return type, the channel) is an error of its
body for `typecheck`, so such a body does not go to `lift` either: a parameter with an
unknown type would reach SLIR as a local with no type. `typecheck` checks the path faults
of a function or a method (CE0140 and CE0107) before it gives the body to `lift`. A body
with a path fault goes on, marked as the next paragraph tells, so that `borrow` reports its
errors too. A body whose walk in `typecheck` reported an error goes on in the same way. A walk that
ends after an error (`AfterAnError`, below) does not give its body to the next pass. The body of a
template check is read in the overlay of its check, and an error of `borrow` there refuses
the template as an error of `typecheck` does.

**A body with an error of `typecheck`.** `typecheck` gives `lift` a body whose
walk or path faults reported an error, or whose walk set the flag `refused_before`, when its
header has no error. It marks the body `typecheck_failed`, and `lift` gives it to `borrow`
with the mark. `borrow` walks such a body with one more rule: a node with no answer is
UNKNOWN. An error hole is unknown, and so is a node that misses an answer that the
completeness check asks for: an expression with no type, a `Destructure` with no element
type, and the other rows of `NEEDS`. A `Call` with a callee is known: an argument of it with
no convention is unknown on its own. A `Match` and a `Loop` are known, because `borrow` reads
no answer of their own: their scrutinee and their condition are unknown on their own, and
each arm and each body is walked (`misses_an_answer` and `KNOWN_WITH`,
`shir/typeck_check.py`). A `Loop` whose iterable has an error has no kind, and the walk of
`borrow` ends at it (`AfterAnError`, below; 7.7). An unknown node has no arm:

- an unknown expression is a read of each expression that it holds (`walk.parts`), each
  through its own arm. A function name that it holds reads nothing. The expression itself
  borrows nothing and moves nothing;
- an unknown interpolation (`Interp`) reads its holes through its own arm, because that arm
  reads no answer of the interpolation itself. The join reads each hole that is known, so a
  later hole that moves or changes its place is reported beside a hole with an error;
- an unknown statement is not walked. The `let` form of an unknown `Destructure` declares
  each binder that has a type, so a later statement can name it;
- an unknown argument borrows its place as its `peek` or `poke` marker is written, and it
  takes no convention. A bloom argument (`xs...`) that `typecheck` refused is unknown
  too;
- at a consuming use, an unknown value gets `ADOPT` (`consume.decide`): it moves no local and
  it is no error.

A check that the arm of a known node makes on the SHAPE of an unknown part still runs:
CE2404 for a `poke` of a field of a temporary, and CE2437 for a `let` of a slice of a
temporary. A write of a constant is a known statement too: its error is CE2096 of
`typecheck`, and the write gate takes the constant as storage, so it gives no CE2429
(`reads.chain_call_boundary`). So `borrow` gives the diagnostic of each statement and each
expression that has its answers, also in the statement of the error of `typecheck`, and
never a diagnostic that reads an answer that `typecheck` did not give. What `borrow` assumes
in an unknown part: no local moves there, and no view starts there. So a use of a name after
an unknown call that names it with `nom` gives no CE2405. A local with no type is PLAIN for
`classify()`, so a use of it never moves it.
`typecheck` types no arm of a `match` whose scrutinee has an error (7.8), so each node of
its arms is unknown, and `borrow` gives no diagnostic in them. The pass writes no row of
such a body, as in the discovery round of a loop: the `OwnershipResults` of the body stay
empty, the pass does not check them, and the body never goes to the SLIR lowering.

**A construct that a pass does not handle, after an error.** In a pass over SHIR, a
construct that the pass does not handle is an internal error (CE0000, `dispatch.unhandled`).
In a body that has an error, or in a program that has one, such a construct is the trace of
that error: a `Loop` with no kind, a write of a C global after
[CE5016](../error-catalog.md#ce5016), an error hole after the error that it stands for. So
`unhandled` raises `AfterAnError` (`internals/diagnostics.py`) there, the pass ends the walk of the
body, and the error of the program is the diagnostic: a diagnostic in the construct or after
it does not come. `typecheck` asks the errors of the unit and of the program
(`has_an_error`), and `borrow` also asks whether the body is marked `typecheck_failed`. A
program that ends with no error never ends a walk in this way. The walk ends with no code
of its own, and the error that came first is the diagnostic: no pass reads on after an error
to give a second one. A correct program that reaches an unhandled construct gets CE0000.

**`lift` on SHIR.** `LiftPass` (`passes/lift.py`) walks the body once (`walk.py`) and stops at
nothing. For each `Lambda`, a lambda in a lambda too, in the order of the walk, it writes the
symbol, the symbol of the body with the suffix `.__lambda_<n>`, and the captures of the node
in slot order. A template check lowers to a check-only function, and an initializer never
lowers, so their name is the prefix. A conversion lowers, so its symbol is the prefix, as for each other body. A body with no
`Lambda` has an empty `LiftResults`, and the dump prints no answer
of `lift`. `check_lift` runs, and the body goes to `borrow`, also a body with an error of
`typecheck`.

**A lambda in `typecheck`.** The arm (`visit/lambdas.py`) walks the body where the lambda
stands, and writes its rows into the `TypeckResults` of the enclosing body. A written
parameter type wins, and a bare parameter takes the type and the mode of the function type of
the position. The channel is the annotation or the channel of that function type, and never
comes from the body. An expression body with no written return type answers the type of its
value. The answer is a `FunctionType`: its `captures` is empty when the lambda captures
nothing, so the value is plain, and it is not empty when it captures, so the value owns.
CE2094 refuses a parameter of an owning type and a capture of a borrow. An error in a lambda
body and one in the enclosing body are both given. A generic call solves its other
arguments first: a lambda with written parameter types is then checked at the part of the
function type that is known, and a bare lambda at a parameter that names a type parameter
solves nothing (CE2060).

**A lambda in `borrow`.** The arm (`borrow/lambdas.py`) takes each capture as a consuming use
at the lambda, and writes its row. A use of a local after its capture is CE2405, and so is a
second capture of an owning local. Then it walks the body as a callable of its own: it starts
from no local of the enclosing body, and each capture has the state of a `poke` parameter. A
borrow of one capture is counted on that capture alone (#1129). A consuming use of a capture
is CE2411, and a capture of a capture of an enclosing lambda too, if it owns. A rebind of a
capture and a write through it are legal, and they stay for the next call.

**A rebind of a function type.** A local whose `let` holds a named function, or a lambda with
no capture, owns nothing, and each use copies it. A rebind to a value that can hold an
environment makes it own on every path after the rebind, so a `let` of it moves
(`rebound_type`). A rebind never takes that answer away. A place of a destructure is a rebind
too: its value is the part of the tuple literal at its path, and a part that the source does
not show (an answer of a call) can hold an environment. The type of each part is read before
the first place is written, and the two forms give the local its new value in one helper
(`_holds_a_new_value`, `passes/borrow/statements.py`). A `poke` borrow of the local can store
any value in it, so the local can hold an environment from the borrow on
(`BorrowState.lend_for_write`, `passes/borrow/state.py`). CE2405 stays in
three cases: a second capture of an owning local, a use of a local after a `let`
moved it from a rebound function value, and the same use when the rebind is in a branch that
may not run.

**The body half of `borrow`.** The declaration half of `borrow` reads the declaration of
the body (a borrowed return), and the mode of each parameter is its `Convention` (8.3). The
body half walks the body through ONE table of arms keyed on the SHIR class, with a row for
each member of `ShirStmt` and `ShirExpr` (`passes/borrow/arms.py`, gate:
`tests/unit/test_borrow_dispatch_is_total.py`). The lookup of an arm and `unhandled` are
the one dispatch of the SHIR passes (`semantics/shir/dispatch.py`), which `typecheck` reads
too: a class with no row is an internal error at the span of the node, and so is a
construct that an arm does not check (after an error, see above). The walk of a block reads the
statements that a path reaches (`reached_statements`, 7.2). A call of a built-in method has
its arm, and `receiver_convention` (8.3) gives its receiver its convention. The arm reads
the receiver (a use after a move is CE2405). A `Guaranteed` receiver stays with its owner,
the call writes an `Inout` receiver after its arguments, and it takes an `Owned` one after
its arguments. Then it reads each argument by its convention row, as a call of a free
function does. A `Static` callee is a call of its
arguments. A `Method` callee reads its receiver by the convention of its `self`
(`check_method_receiver`, `passes/borrow/calls.py`), after the entry of the call:
`Guaranteed` is a read and the implicit shared borrow of the receiver; `InGuaranteed` is a
read and a `peek` of its owner; each of the two ends when the call returns
(`borrows.end_receiver_borrow`), and only a marked argument of the same call conflicts with it; `Inout` is the write gate and then a `poke` of its owner
(`borrow_of_constant` refuses a constant, [CE2400](../error-catalog.md#ce2400), and
`reject_readonly_write` refuses a read-only place and a temporary,
[CE2429](../error-catalog.md#ce2429)), and after the arguments the change of the owner, so
a view that the same call reads is [CE2412](../error-catalog.md#ce2412), "read by the call
that changes it"; `Owned` takes the receiver after the arguments, a consuming use that
names the method in [CE2435](../error-catalog.md#ce2435), with the help of
[CE2411](../error-catalog.md#ce2411) to copy. A `BuiltinStatic` callee is a call of its
arguments with the convention of each row: `string.from_bytes` consumes its array. An
`Extern` callee is a call of its arguments with the convention of each declared mode: a
`poke u8[]` is the exclusive borrow of its place for the statement, and each other argument
is a read. The typecheck pass records only the callees
`Free`, `Extern`, `Intrinsic`, `Builtin`, `BuiltinStatic`, `Method` and `Static`, so a
call with another callee in this pass is an internal error. The state of the walk
(`BorrowState`, `FlowFacts`) is keyed by `LocalId`, because a hidden local has no source
name, and a diagnostic names a local by the name of its `ShirLocal`. The pass decides the
`Ownership` of each consuming use ONE time, with `classify()`, and one function writes the
row (`consume.decide`, gate: `tests/unit/test_consuming_use_coverage.py`). The convention of
a call argument is the row of `typecheck`, and `borrow` does not derive it again: the `nom`
marker is compared against the declared mode by `typecheck` (CE2427). A `peek x` or a `poke
x` argument borrows its place for the statement with the mode that the source writes, so a
`poke` argument for a `peek` parameter keeps the `InGuaranteed` convention of the parameter
and is still a `poke` borrow of its place (CE2408 for a read-only place).

The arm of a call has one order (`calls.check_call`). First it reads each operand in the written
order: a built-in or an extension receiver, or the function value of an indirect call, and then
the arguments; a `peek` or a `poke` argument borrows its place there. Then an extension receiver
that is no `nom self` takes its borrow. Then each argument with no `peek` or `poke` marker takes
its convention by its position: first each implicit shared borrow, and then each `Owned` argument.
A `nom self` receiver is taken last. So a take and a borrow of one value in one call
conflict in both orders ([CE2401](../error-catalog.md#ce2401)).

**A constant in `borrow`.** A constant is read-only storage that the program keeps: a
`ConstRef` has an address and no state of the walk. A `peek` of it, a `poke` of it and the
value of a reference `let` (`let poke T x = STEP`) reach the one arm of a borrowed place
(`borrows.check_borrow`). The arm reads the record of the constant in the scope of the
body, bare or behind an alias (`NamespaceTable.constant_record`), and asks the one gate
`reject_borrow_of_constant` (`semantics/constant_borrow.py`): a `peek` reads the constant,
and a `poke` is [CE2400](../error-catalog.md#ce2400) at the place. A stdlib constant
(`PI`) has no record and no storage, so both modes are CE2400 there. The `scope` pass asks
the gate only for a name that SHIR keeps as no `ConstRef`: a top-level function and a
namespace. A take of a constant is a consuming use (CE2436, `consume.reject_move_of_storage`).
In an initializer body, the constant evaluator makes each value, so the provenance of each
consuming use there is FRESH: the `Return` adopts its value, and `const string ALIAS =
GREETING` is no take of `GREETING`.

When the walk of a body ends with no error, `check_ownership` runs, and
`borrow` queues the body for the SLIR stage (8.2). The SLIR stage takes no initializer body
(8.2). It runs after the body passes of the whole program, and the gate (`slir/gate.py`)
selects the queued bodies that lower: an error of a whole-program stage before the per-unit
loop, except `docs`, stops every body, and any other error stops its own body, the copies
of it, and each body that depends on a declaration with an error outside its bodies (CE2416
of an enum payload). So no body with an error of `typecheck` or of `borrow` reaches the SLIR
lowering, and the program gets no internal error of the verifier after its real error. After an analysis with no error, the pipeline checks the
error holes (`check_error_holes`), and the backend emits each body from its SLIR (8.2).

**Control flow in `borrow`.** The joins read the one path predicate of 7.5. An `If`
checks each block from the state after its condition, and the paths that reach the code
after it JOIN: a block that ends in a `Return`, a `Break` or a `Continue` leaves by its own
exit, and an `If` with no `otherwise` has the path that skips `then`. A `Match` reads its
scrutinee, and a `Match` with `consumes` takes it over, a consuming use. Its arms are
exclusive paths: each arm starts from the state after the scrutinee, and the paths that
reach the code after the match join as the blocks of an `If` do. The arms cover each value
(`typecheck` refuses a match that misses one), so no path skips the arms. A literal arm
(`Wildcard`, `Literal`, `IntRange`, and an `Or` of them) binds no name. A `Variant` and a
`Tuple` bind the local of each `PatBinding` in them, at any depth. Each arm declares its
binders before its body: a bare binder of a plain payload or of a plain tuple part is a
read-only view of it (CE2414 for a write or a rebind, with a note at the name of the
variant, or at the tuple pattern, that binds it), and a position that takes it takes a
copy (`ADOPT`). The alternatives of `|` share one local, and the first alternative gives
the span of the note. A bare binder of a part of a tuple literal of plain values is a
copy. A bare binder of a payload or a part that OWNS is a
borrowed view of it: a let-borrow of the owner of the scrutinee, with `Loan` rows (see
the rows above), and SLIR lowering gives it a view local (8.9). A `peek` or a `poke` binder
is a reference binding: it borrows its payload place with its mode for the whole arm, and
SLIR lowering gives it an address local (8.2). An `Own(...)` pattern binds the binders of
its pointee in the same way: a bare binder is a view (or a copy of a plain pointee) with
the note at the name of the variant or the tuple pattern that holds the `Own`, and
`Own(peek h)` or `Own(poke h)` is a reference binding of the pointee, which keeps its
reference type: a write through a `peek` one is [CE2408](../error-catalog.md#ce2408), and
it freezes the owners of the scrutinee to its last use whatever the type of the pointee
([CE2412](../error-catalog.md#ce2412)). A `nom` binder TAKES its payload
(`passes/borrow/pattern_takes.py`): it is an owned local of the arm, with no region, so a
later use after a move of it is CE2405 (the check of a move on SLIR) and a move of it on
some paths of the arm gives it a drop flag (8.10, rule 4). The match must own the scrutinee: a temporary (a FRESH value), or
`match nom r:`; a `nom` binder under any other match is
[CE2432](../error-catalog.md#ce2432) at the binder, with a note at the owner of the
scrutinee, and a help that names `match nom` (or a `.clone()`, when no name owns the
scrutinee, a get-out of a temporary). An arm that takes one owning payload takes the variant
whole, so a path that takes one and leaves another owning position (a bare binder, a
reference binder, an `Own(...)` or a `_`) is [CE2433](../error-catalog.md#ce2433) at the
position that it leaves, with a note at the taken binder. Each part of an in-place tuple
literal is a scrutinee of its own for both rules. `Own(nom x)` is refused by the AST
builder ([CE2434](../error-catalog.md#ce2434)). A `peek` or `poke` binder of a variant
payload or of a tuple part is a reference binding of its payload place (see "A reference in
`borrow`" below). The owners that the binders of an arm freeze are released at the end of
the arm, so a second match on the same owner is no second borrow. A tuple
literal as the scrutinee builds NO tuple, of plain parts and of owning parts alike (ruling 3
of `tuples.md`, `in_place_parts`), at each depth: each LEAF is a root of its own, which the
match reads; a nested tuple literal builds no tuple either (a binder of a whole nested
position is CE2445 of the typecheck pass, so this pass never reads such a match). A leaf is a consuming use only when the match
consumes (`match nom (a, b):` takes each leaf), and a binder of a leaf views that leaf, so
its owners are the owners of the leaf. A binder of a leaf of a tuple literal is a view of that
leaf, and [CE2411](../error-catalog.md#ce2411) and [CE2412](../error-catalog.md#ce2412) at it carry
a note at the binder. A `Loop` with a
`Cond` source reads its condition once, at the entry, and checks its body in rounds.
The first is a DISCOVERY round, which runs again while a local of a function type gets a
value that can hold an environment, or a local loses the fact that it owns no heap: it
reports no error, writes no row and records no exit, and it gives the facts that come round the back edge (the end of the body and each
`Continue`). The last round starts from the entry joined with that back edge, and it
reports and writes each row once. The code after the loop sees that fixed point joined
with each `Break` path of the last round. A `CountedRange` loop reads the bounds of its
range once, at the entry, and declares its binder as a read-only view, as a bare binder of
a match is: a write or a rebind of it is CE2414, with a note at the binder. Then it checks
its body as a `Cond` loop does. A `Loop` with any other `Items` source walks an iterator
(`passes/borrow/walks.py`): a direct walk freezes the owner of its container for the loop
(the owners of its sources for the answer of a call with a `peek` return), and each next round is
a use of a container that is a view. A walk of any other temporary reads storage that only the
loop keeps, so it freezes nothing (#1014).
A `Protocol` or an `IteratorValue` walk takes its iterator, or walks it in place (4.4).
A `While` loop has no iterator, so it has no walk-in-place row: that row is a fact of a
`Protocol` or an `IteratorValue` walk alone. `walk_place` (`semantics/places.py`) reads a
SHIR place through the adapter of its tree, with the same `Step` and `Walked` as the AST
walk of the `scope` pass.

**A field in `borrow`.** The pass tracks whole locals, not the places in them, so each rule
of a field place is a rule of the ROOT of the place, which `walk_place` finds through the
field steps (`loans.owner_of`). A `Field` reads its base: a read of a field of a moved
local is CE2405 at the local. A field is storage that the owner of its base keeps, so a
consuming use of it is a read through that owner (`Provenance.BORROWED`): a plain field
gets `ADOPT`, also off a constant and off a call, and an owning field gets `REJECT`, which
is CE2411 at the field and a let-borrow of the root at a `let`. So a field of a
constant is never taken: `K.name` of a `string` field is CE2411 in a `return` and a
borrowed view in a `let`, and the program does not drop the constant. An unmarked argument
that reads an owning field is a shared borrow of the root for the call, at its field place
(`Place.fields`). A `poke self` or `peek self` receiver that is a field borrows its field
place too (#1456; this retires the whole-root rule of a `poke self` receiver). Two of these
borrows conflict only when their places overlap (`state.places_overlap`: a field path that
is no prefix of the other is a sibling; an index step makes the whole base the place). So
`h.items.add(h.more)` with a `poke self` receiver is legal, and `h.items.add(h.items)` is
CE2407. A `peek` or a `poke` of a field borrows its field place too (#1461), with the rules
of a borrow of a local (CE2403, CE2407, CE2408, CE2412): `swap(poke p.x, poke p.y)` is
legal, and `swap(poke p.x, poke p.x)` is CE2403. A lent iterator of a producer that a call
takes (`p.left.add_all(nom p.right.iter())`) holds the field place of its container, and a
bare foreach item holds the field place of the walked container (its `Loan` row):
a `poke self` call on a sibling field in the body does not change it. SLIR keeps the
same field place in the region of the item (`lower_views._region_root`); a field of a constant goes to
`reject_borrow_of_constant` at the name of the constant, and a field of a temporary is
CE2404. Its text spells each field after a root that a call of a function or a construction
gives as `<expression>` (`make().x` is `<expression>.x`, `temporary_spelled`). A field write goes through `reject_readonly_write` at the root, at the
statement: CE2408, CE2414, CE2421, CE2422, CE2426, and CE2429 for a root past a call
boundary, with a note at the boundary. Then the field is read, the value is checked, a
change of the root is a change of each view of it (the check of a view on SLIR gives
CE2412 at a later use), and the value is a consuming use. Each field of a `StructInit`, in the written
order (7.4), and each part of a `TupleInit` is a consuming use by its position, as each
payload of an `EnumInit` is. A construction reads each field (each payload) first and then
takes each, as a call does with its arguments, so two takes of one local in one construction
are one take (8.9, `Take`). A root that the pass does not check (a `GlobalRef`) is an
internal error.

**A marked field take in `borrow`.** A `Take` (`nom s.out` in a `let`, a `return` or the
value of a destructure) and a `nom` argument on a field (`f(nom s.out)`, a `nom` field of a
construction) are a take when the field is ONE step off a local that the body OWNS and the
field owns (`passes/borrow/takes.py`). The take has a `move` row (on the `Take`, or on the
`Field` of the argument) and spends the WHOLE receiver: a consuming use of the local with
no row of its own, so a later mention is CE2405, a live borrow of the local in the
statement is CE2401, and a take on some paths gives the local a drop flag (8.10, rule 4). A `Take`
of a whole local is CE2446 at the `nom`, when its statement gave no other error: the position
consumes the local with no marker, so SLIR never reads such a `Take`. Any other
`Take` is its place, and the marker is inert: the `Take` gets the decision of its place,
which a position decides as for the place alone (a chain `nom a.b.c` and a take through a
borrow read through an owner: a let-borrow in a `let`, CE2411 at a consuming use).

**An array in `borrow`.** Each `Single` element of an `ArrayInit` is a consuming use by its
position. The value of a `Repeat` is read, then its count (7.4), and a range run reads its
bounds. An `Index` reads its base, then its index, and a `Slice` reads its base, then its
bounds. A plain element is a copy (`ADOPT`). A slice is a BORROWED `T[]` view of the owner of
its array: its row is `REJECT`, so a consuming use is [CE2411](../error-catalog.md#ce2411),
and a `let` of it is a `let`-borrow of the owner. A `let` of a slice of a temporary is
[CE2437](../error-catalog.md#ce2437). A `peek` of a slice is a shared borrow of the owner, a
`poke` of it goes through the gate of a write ([CE2426](../error-catalog.md#ce2426)), and a
`peek` or a `poke` of an element is [CE2404](../error-catalog.md#ce2404). An unmarked
argument that reads a slice, or an element that owns, is a shared borrow of its root for the
call, as an owning field is ([CE2407](../error-catalog.md#ce2407) beside a `poke` of the
root). An element write has the gates of a field write. The receiver of an array method is
read first. The pass takes no borrow for it. An `Inout` receiver is written after the
arguments, through the one gate of a write (`reject_readonly_write`); a change of an owner
that a live view reads is the check of a view on SLIR (8.6). A bulk copy
that reads the array that it grows is [CE2430](../error-catalog.md#ce2430): the check sees
through a slice to its array. A `destroy()` call as a statement marks the local destroyed,
and a later use is [CE2406](../error-catalog.md#ce2406). An array whose element owns has
the same arms. A `Single` element moves a local and adopts a new value, and an element or a
field of another owner there is [CE2411](../error-catalog.md#ce2411). A repeated value is a
borrow, so a later use of it is legal. An element of an owning array is a read through its
root, as a slice is: a position that takes it refuses it (CE2411), a `let` of it is a
`let`-borrow of the root with its `Loan` rows, and a change of the root while the binding
lives is [CE2412](../error-catalog.md#ce2412). The element of `push` and the value of
`insert` are consuming uses (`argument_conventions`). `get`, `first` and `last` of an array
answer a view of the receiver (`answers_view`), as those of a List do. A refill (`fill`)
whose argument reads a slot of the owning array that it refills is CE2430
(`reject_refill_from_own_slot`): an index and a get-out read as any slot, so `xs.fill(xs[0])`
is refused. The refill frees each slot before it stores the copy, so the slot of the argument is
freed, and each later slot would copy freed storage. A plain element is read by value, so it is
legal. `iter()` on an array is a producer: it makes a lent iterator over a place, and
an owned one over a temporary (`passes/borrow/iterators.py`).

**A `var` in `borrow`.** A `var` is storage that the program keeps for its whole run, with
an address and no owner that can hand its value away (`unit-storage.md`). A read of a
`StorageRef` reads nothing that the body owns: a `var` always holds its value. A consuming
use of a `var` has the provenance `OWNED`: a plain `var` copies out (`ADOPT`), and a take
of a `var` that owns is [CE2436](../error-catalog.md#ce2436) at the name, "a unit
variable" (`consume.reject_move_of_storage`, the one rule of a constant and a `var`). A
rebind of a `var` is legal in every body, and its value is a consuming use. A `peek` or a
`poke` of a `var` or of its field, and a `peek self` or a `poke self` receiver in it, are
counted for the statement on the state of the `var` (`borrows.storage_state`, keyed by the
symbol of its global, made at its first borrow): two `poke` borrows of one `var` in one
call are [CE2403](../error-catalog.md#ce2403), and a `peek` beside a `poke`
[CE2407](../error-catalog.md#ce2407). An element of a `var` has no stable address (CE2404),
as an element of a local. A write of a field or of an element of a `var` passes the gate of
a write: the `var` is the root of the place, so no call boundary cuts it
(`reads.chain_call_boundary`). A plain `var` has no `let`-borrow. A `let`-borrow out of a
`var` that owns freezes the `var` by the symbol of its global, and a rebind of the `var`
changes the borrow, as a rebind of a local does: a later use of the borrow is
[CE2412](../error-catalog.md#ce2412) (`statements._check_storage_rebind`). An unmarked
argument of a `var` that owns is a shared borrow of its state, as for a local
(`borrows.register_implicit_borrow`), so a `poke` of it in the same call is
[CE2407](../error-catalog.md#ce2407); and a bulk write may not read the `var` that it
grows ([CE2430](../error-catalog.md#ce2430), `calls.reject_self_aliasing_copy`). The `Loan` row
of such a borrow names the symbol as its owner, and SLIR lowering makes the `Global` of it
(`lower_globals.owner_place`).

**A reference in `borrow`.** A reference `let` and a `peek` or `poke` binder of a pattern
point INTO a place (`passes/borrow/references.py`). The state of the local keeps the
reference type: a write through a `peek` one is [CE2408](../error-catalog.md#ce2408), and a
consuming use of either is [CE2411](../error-catalog.md#ce2411). The place is read, and a
constant root goes to `reject_borrow_of_constant` (a `peek` binds, a `poke` is
[CE2400](../error-catalog.md#ce2400)). The gates come before the freeze of the owner: a
`poke` through a `peek` root is CE2408, with a note at the root; a `poke` passes the write
gate of the root (`reject_readonly_write`, with the receiver `o` for `o.get()` and `m` for
`m.get_or_insert(k, v)`; a call whose write that gate refused has the one error); a second
reference of one owner is [CE2403](../error-catalog.md#ce2403) or
[CE2407](../error-catalog.md#ce2407), with a note at the other binding; and a `poke`
changes each let-borrow of the owner (CE2412 at a later use of it). The loans of the local
are recorded (`record_loans`), and its region runs to its last use (`_second_reference` and
the check of a view, `slir/borrowck/views.py`). A binder of a match that
only borrows a root that is no place is CE2404: a root that a name keeps through a `??`, a
get-out or an `or_err` is borrowed. A `get`, a `first` or a `last` of a container on a place is
a place here when it is the whole scrutinee (`places.slot_receiver`): the binder points into the
slot, the receiver is the place that the write gate reads, and a `poke` moves no storage of the
container. A `poke` item of a walk changes an element of the container, so it reaches only a
view whose loan overlaps the element (`same_storage`, `slir/borrowck/views.py`, over the
places that `record_loans` keeps in `BorrowState.places`). A write through a `poke` reference
does the same for each place behind the reference (`through`, `slir/borrowck/touches.py`), with
the steps of the write after the place of the reference. A `let peek` or a `let poke` whose value is no
place is
[CE2404](../error-catalog.md#ce2404), and the reference freezes no owner, so a later change of the
owner is no [CE2412](../error-catalog.md#ce2412). The
binders of one pattern are siblings, and their
region is over the arm. A `poke` of a `var` changes the `var` for each let-borrow of it. An
extension receiver is read before the arguments and takes its borrow after them, so a
`poke` receiver beside a `peek` argument of the same owner is CE2407 at the receiver, with
the note at the argument. A `while` loop reads each local of its condition again at the
back edge of the round that reports, so a view that the condition reads and whose owner
the body changes is CE2412 there.

**A `peek` return in `borrow`.** The declaration half reads the borrowed return of the body
and its source set by local (`passes/borrow/borrowed_returns.py`). A `return` in the body
hands a VIEW to the caller: the value, or the payload of `Result.Ok(...)`, must be a borrow
whose owner is a source, else it is [CE2443](../error-catalog.md#ce2443) with a note at the
`peek` of the declaration. The owner of a place is its root; a `let` of a view is judged by
its owners, and the answer of another call with a `peek` return by the owners of its
sources. The refused shapes are a borrow of a local, of a parameter that is not a source, of
a temporary, an owned value, and a view of a fixed array that is inline in a copy of a source in
the frame (`frame_storage.py`, #1649). The value gets an `ADOPT` row, and nothing moves.
`Result.Err(...)` is an ordinary return. A monomorphized copy of a template does not judge a
value that owns nothing: the template check judged it. At a CALL, the answer is a view:
its provenance is `BORROWED`, a `??` over it reads through, and a position that takes it
over is CE2411. A `let` of it is a let-borrow of the owner of each source argument (the
owners of a source that is the answer of a call with a `peek` return are the owners of its
sources; a literal has none), with `Loan` rows. A `let` of a plain answer is a copy, and it
still freezes those owners; a `let` of a plain field or element of the answer freezes nothing. A bare binder of a match over the answer views the same owners,
and a `nom` binder there is CE2432. A source argument that is a temporary is legal in one
statement, and a `let` of the answer is [CE2444](../error-catalog.md#ce2444), with a note at
the temporary. A source argument that is a lent iterator over a temporary is one too. A call
that takes an iterator which can own storage at a `nom Iterator@(T)` parameter frees that storage
before its answer is read, so the call is CE2444 also with no `let` (`settle_taken_iterators`).
Else the call gets the row of the owners of the taken iterators, and SLIR lowering puts the view
of the answer in a region over them (`view_of_answer`). A `nom` parameter of the body itself is
not in the row: the call takes it, and its storage is the caller's. A rebind of a view local
does not take the answer of such a call (CE2426). A call with a `peek` return that answers an iterator makes a lent iterator
with its state on the heap (`settle_borrowed_iterator`).

**A destructure in `borrow`.** The value is checked first, as a consuming use. A value of
plain elements is a copy (`ADOPT`). A value that owns is OWNED or BORROWED, by its
provenance: a `Destructure` owns from an owned value and borrows from a borrow
(`tuples.md`). An owned value (a new value, or a local that the body owns) gets `MOVE` (a
new value `ADOPT`): the destructure takes each part, and each binder owns its element. A
borrowed value (a parameter, a field, a binder, a let-borrow) gets `REJECT`, with no error:
in the `let` form each binder is a borrowed view of its element, which freezes the owners
of the value while it lives (CE2412, CE2411 for a consuming use of it, CE2414 for a write),
and a binder of an owning element has `Loan` rows (its region runs to its last use after
the destructure). SLIR lowering reads those rows (8.9). A `let` declares each binder, at any
nesting level, as a local of its own. A rebind form then
rebinds each place from left to right, at the span of the place: a `LocalRef` through the
gates of a rebind of a local (CE2408, CE2414, CE2426 for a view of another value's storage;
a by-value parameter is storage of its own and is rebindable), a `StorageRef` with no gate
(a `var` is storage of its own), and a `Field` through the gates of a field write. Each
place takes its part, so a place of an owning element of a borrowed value is the consuming
use of a borrow ([CE2411](../error-catalog.md#ce2411)), right after the gates of that
place: one diagnostic for each such place, at the place, which names the element as the
value and its path (`p.0`), with a note at the destructure, as for `a := p.0`. A place of a plain element copies it. So a rebind of a view is its error also when
the value owns.

**Moves.** `borrow` gives no error for a use after a move. It writes the `Ownership` of
each consuming use (`move`, `adopt`, `reject`), and SLIR lowering reads the `move` rows to
track the state of each owning local (8.10). A use of a local after a move or a `destroy`
on some path is the check of a move on SLIR (`slir/borrowck/moves.py`, 8.13): CE2405,
CE2435 for the receiver of a `nom self` method, or CE2406 (for a part too). The check runs on
the SLIR of a body, so a body with an error of its own, or a body that the gate stops
(`slir/gate.py`), gets no move fault until the other error is fixed; a fault in another body is
reported. Two facts of a move stay in `borrow`, for its own rules: a move in the open statement
ends the borrows of the statement (`moved_in_statement`), and a local that a consuming use took
on some path, with no rebind after it (`BorrowState.taken`, a path fact of `FlowFacts`, joined
by union), gets no CE2446 for a `nom` on it (the check of a move gives its one error) and, for a
`nom` iterator parameter, no loan over it (`went_on`). A `Guaranteed` parameter that owns holds
the value of the caller: a rebind gives it a value of its own (8.10, rule 5), but a use of it
stays a borrow, so a `nom` and a `return` of it are [CE2411](../error-catalog.md#ce2411).

**The completeness checks.** `check_ownership` runs when `borrow` ends a body with no
error. It reads `TypeckResults` and `LiftResults` for the positions, and it needs an
`Ownership` for each consuming use and each capture; LENT or OWNED for each producer over a
container and each lazy adapter, except the iterable of a `Cursor` or a `HashMapCursor`
walk, which makes no value; a heap decision for each lent one; and a walk-in-place answer
for each `Loop` of kind `Protocol` or `IteratorValue`. A `REJECT` row is legal only at
the four positions of a borrowed view above. The clone of an iterator and a borrowed call
that answers an iterator (a call with a source row, 7.3, whose answer is an iterator) have
LENT or OWNED too, and the check asks for them (`_makes_an_iterator`). `check_lift`
(`semantics/shir/lift_check.py`) runs when `lift` ends a body with no error, and it needs a
symbol and an environment for each `Lambda`, a lambda in the body of a lambda too. A gap of
either check is the internal error [CE0157](../error-catalog.md#ce0157), which names the
pass, the table, the answer, the class of the node, its position and the body.

**The dump.** `--dump-shir` prints the answers of both tables in place, where a row exists:
the `Ownership` of a consuming use as a word before the node (`move LocalRef(_0)`,
`adopt Lit(2)`, `reject ...`), the name of the answer in lower case (not a SLIR operand,
which is `Copy`, `Move` or `Const`); `iterator: lent` or
`iterator: owned` and `heap: true` or `heap: false` after the arguments of an iterator
call; `in_place: true` or `in_place: false` after the body of a `Loop`; and
`symbol: "<symbol>"` and `env: [(move _4), (adopt _5)]` after the fields of a `Lambda`,
each capture with its `Ownership` row. The source row of
`typecheck` prints as
`borrows: [0, -1]` after the arguments of a call with a `peek` return. With no row, the
text does not change: a body that `borrow` did not reach prints no answer of it, and a body
whose walk ended after an error prints the rows that the walk wrote before its end.

### 7.10 AST to SHIR, node by node

| AST | SHIR |
|---|---|
| `Name` | `LocalRef` / `ConstRef` / `StorageRef` / `GlobalRef`, from `Bindings` |
| `IntLit`, `FloatLit`, `BoolLit`, `BlankLit`, `StringLit` | `Lit` |
| `Call`, `MethodCall`, `DotCall` | `Call` with a `CallTarget`, the written type arguments on a `Named` target; a struct name gives `StructInit`, also behind an alias and also when the name is a function of another unit (#1076); a variant of an enum gives `EnumInit` |
| `Print`, `PrintLn` | `ExprStmt` of a `Call` with a `BuiltinFn` target |
| `Let`, `Rebind` | `Assign` with `is_init`; a `Let` with targets gives `Destructure`; the split tuple rebind of the AST builder gives one `Destructure` with `Place` targets |
| `If` | `If`; each `elif` is an `If`, the one statement of the `otherwise` block of the arm before it |
| `Return`, `ExprStmt`, `Break`, `Continue` | the node of the same name |
| `Assert` | `Assert` |
| `While` | `Loop` with a `Cond` source |
| `Foreach` | `Loop` with an `Items` source; the walk kind is one of five `typecheck` answers. The `let` of a `??` binder and the destructure of a tuple binder stay the first statement of the body, as the AST builder made them |
| `ArrayLiteral`, `DynamicArrayNew`, `DynamicArrayFrom`, `ArrayElement` | `ArrayInit` with runs: `Fixed` for `[...]`, `Dynamic` for `from([...])` and `new()` |
| `EnumConstructor` | `EnumInit` |
| `TupleLiteral` | `TupleInit` |
| `MemberAccess` | `Field`; `ConstRef` / `StorageRef` / `GlobalRef` through a namespace, a C global of an `unsafe external` block included (`libc.environ`); `EnumInit` for a unit variant (`Sign.Plus`); any other member of a type (`Sign.Nope`, CE2045) is an error hole (7.4) |
| `IndexAccess` | `Index` with the `unchecked` mark of the builder (4.9), or `Slice` when the index is a range; a reversed range (`data[(0..3).rev()]`, CE2122) is an error hole (7.4), because `Slice` has no field for it |
| `CastExpr` | `Cast` |
| `TryExpr` | `Try`, **kept** |
| `InterpolatedString` | `Interp`, **kept**: each text part as written, an empty one too, and each hole as an expression |
| `Expand` | `Expand` in a template check body; nothing in an instance (4.5) |
| `Spread` (bloom `arr...`) | the array operand, forwarded whole: an `Arg` with `bloom`, a `Guaranteed` borrow of its source; SLIR lowering passes the place of the source |
| `Borrow` | `Borrow`; in a call argument, the `marker` of the `Arg` |
| a `nom`-marked field read | `Take`, or an `Owned` marker on the `Arg` |
| `RangeExpr` | `Range`, a run of an `ArrayInit`, or a `Slice` bound |
| `UnaryOp`, `BinaryOp` | `Unary`, `Binary` |
| `Lambda` | `Lambda`; a parameter is a `LambdaParam`, with its name, written type and span on its local. A block body is the body; an expression body is a block of one `Return`, with `expr_body` |
| `Match`, `MatchArm` and the 9 pattern classes | `Match`, `Arm`, `Pattern`, `PatBinding` |

The 52 body classes of the AST become 40 SHIR nodes: 22 expressions, 11 statements and 7
patterns. The count is not the gain. The gain is that each SHIR node has one meaning, and
the meaning that only `typecheck` knows is a table entry and not a test in the backend.

### 7.11 What SHIR does not have

No basic blocks. No SSA. No drop instructions. No type parameters, except the opaque ones
of a template check body. No mangled symbols in the tree: a lifted lambda's symbol is a
`LiftResults` row. Those belong to SLIR, or are already gone.

---

## 8. SLIR: the Sushi Low-level IR

**Purpose:** input to code generation.

**Shape:** a control-flow graph. Basic blocks, explicit terminators, no nesting.

### 8.1 The three model decisions

**Conventions from Swift SIL.** Fact 4.1: Sushi's declared modes map one-for-one onto
SIL's calling conventions, and MIR has no equivalent concept. Every SLIR call argument and
every parameter carries an explicit `Convention`.

**Value model from Rust MIR: places and locals, NOT SSA.** Drop elaboration and clone
elision are questions about *storage*, not about values: "has this slot been moved out of"
is a question about a place. This is why MIR is not SSA, and it holds here. LLVM's
`mem2reg` builds SSA, so constructing phi nodes is duplicated work.

Swift does ownership inside SSA (OSSA), and it is possible. It also took Apple years. If
SLIR ever goes SSA, use **block parameters** (Cranelift, SIL, MLIR) and not phi nodes: no
per-predecessor bookkeeping, and an edit of the CFG does not mean a rewrite of phi lists.

**No unwinding machinery, anywhere.** Fact 4.2. This is where SLIR is smaller than
MIR, and it is the decision most easily lost by somebody who copies MIR without thinking:

- a call needs no unwind successor, so **`Call` is a statement, not a terminator**
- there are no cleanup blocks and no landing pads
- drop elaboration has to be correct on normal control flow only

With `Call` as a statement, blocks are longer, flatter and far easier to read. In MIR every
call splits a block. In SLIR none do.

### 8.2 The unit

```
SlirFunction
  symbol : str                       # the mangled name; monomorphic (9.1)
  name   : str                       # the declared source name; the printer writes it
  unit   : str                       # the declaring unit; the module it goes into
  params : [(LocalId, Convention)]
  locals : [SlirLocal]
  blocks : [SlirBlock]
  entry  : BlockId
  environment : LocalId | None       # the function of a lambda: its environment `_1`
  lifted : [SlirFunction]            # the functions cut from the lambdas of the body (8.9)

SlirLocal
  id   : LocalId
  ty   : Type
  view : bool                        # a borrowed view: no drop, no move (8.10, rule 8)
  name : str | None                  # the source name where there is one, for diagnostics
  loc  : Span | None

SlirBlock
  id         : BlockId
  statements : [SlirStatement]       # each carries a Span
  terminator : SlirTerminator        # carries a Span
```

`locals[0]` is always the return slot, written `_0`.

**A view local.** A local with `view` holds a borrowed VIEW: a shallow copy of a value that
an owner keeps. Lowering writes it with a `Copy` of the place that it views, or with a `Slice` of it, ONE
time on each path, and nothing writes it again on that path: a binder of an alternative of a
pattern is written one time on each path of its arm (8.9). The one exception is the rebind
of a `let` of a view to a view of a part of its owners (rule S9 of `slices.md`,
`rebind_view`): it writes the local again, in a region of its own over the owners of the
new value, and drops nothing. Four sources make a view local:
a `REJECT` row at a position of a borrowed view (7.9), a bare binder over an owning payload
(8.9), the answer of a call that is a view (7.9), and the answer of a call of a function
with a `peek` return (8.9). A binder of the `let` form of a `Destructure` that borrows (7.9,
8.9) is a view local too. The local that a `Slice` writes is a view by the rule of 8.7. A
view of a `let` whose owner is a TEMPORARY (`let string s = make().name`, `let
Maybe@(string) m = make().get(0)`) keeps the temporary: the root of the place that it reads
(through the receiver of each get-out) goes into a HIDDEN OWNER local of the block of the
`let`, a local with no source name that owns the value and drops at each exit of the block
(8.10, rule 2). The region of the view is over that local. A view local owns nothing: drop
placement gives it no `Drop` (8.10, rule 8), and the verifier refuses a `Drop` of it, a
`Move` of it and an `Owned` argument of an owning part of it (8.13). A `Copy` of a plain
part is a copy, so an `Owned` argument takes it. The shallow copy is safe, because
`borrow` freezes each owner of the view while the view lives (CE2412). The printer writes
`view` after the type: `let _5: string view` (and the source name after it, `// s`). The
other option, a `Ref` into a pointer local and a `Deref` at each read, gives the same answer
with one more indirection at each read, and the value of a `string` or a `T[]` crosses by
value in every other position.

**The `_0` of a `peek` return.** A function or a method with a `peek` return whose answer
owns gives its return slot `view`: `_0` holds a view of a source (8.9), and the callee
never drops it. More than one statement writes it, one time on each path to a `return`,
by a `Copy` of a place, by the aggregate of the `Ok` or the `Err` of a `peek T | E`, or by a
call whose answer is a view. A `peek` return of a plain type gives an ordinary `_0`: the
answer is a plain copy.

**A local by address.** The answer of a `peek T[N]` function is the address of the array
(#1711). The LLVM function answers a pointer, and its last parameter is a slot of the caller: an
array in the frame of the function is copied there, and the answer is the address of the slot.
`_0` of such a function, and the view local that holds the answer for a view of it, have the
type `T[N]` and the mark `by address` (`SlirLocal.by_address`): a read of the local reads the
storage of the source. Any other read of the answer copies it. A `Result` holds its payload
inline, so the answer of a `peek T[N] | E` stays a copy: a view of the payload reads a hidden local
of the block, and a write of the source under that view is CE2412 (8.6, #1721). The payload of a
`Result` that is in a place (`r??[1..]`) has a place too: the view reads it there, and a write of
`r` under the view is CE2412 (#1729). When a bound of the slice can call, the payload goes into a
view local of the statement first, so a bound that writes `r` is CE2412 also. The payload of an
`Own` in a place is held in the same way. The row `answers_from_the_frame` of `borrow` says which
`return` gives an array in the frame.

**An address local.** A reference binding points INTO a place: `let poke T x = <place>`,
`let peek T x = <place>`, a `peek` or `poke` binder of a pattern, and `Own(poke x)`. Its
local is an ADDRESS local. Its one write on each path is `Ref(place, mode)` (8.7), before
its first use (a `peek` or `poke` binder of an alternative is written one time on each path
of its arm, 8.9), and every later use reads and writes it as an ordinary local (`copy _5`,
`_5 = ...`): the emitter gives it the address of the place as its storage. Its type is the
type of the place, as the type of the local of an `InGuaranteed` or an `Inout` parameter is.
This is the rule of a `peek` or `poke` parameter (8.3): one rule for a parameter and a
reference local. An address local never drops and never moves (8.10, rule 8), and its place
stands in a region (8.6), to its last use (the liveness on SLIR, 7.9). `SlirLocal` has no field
for it: the address locals of a function are the locals that a `Ref` writes
(`address_locals`, `semantics/slir/function.py`),
and drop placement, the verifier and the emitter read that one function. The emitter gives
an address local an entry-block slot of a pointer, the `Ref` stores the address of its
place there, and each use reads the address from the slot.

The printer writes the source name of a function and of a callee (`fn greet`,
`call @decorate`), not the symbol (`test_spine_greet$greet`, `user_main`). The symbol is
for the module and the link step.

A statement that lowering synthesizes (a `Drop`, a flag write, a `StorageDead`, a bounds
check) takes the `Span` of the construct that caused it: the scope exit, the move, the
index. No statement has an empty span (8.13).

**Where SLIR lives.** The package is `semantics/slir/`, and it never imports the backend:
the node modules (`ids.py`, `places.py`, `constants.py`, `rvalues.py`, `statements.py`,
`terminators.py`, `function.py`), the lowering (`lower.py`, with the control-flow arms in
`lower_control.py`, the arm of `??` in `lower_try.py`, a cast and the call of a conversion
in `lower_conversions.py`, the arm of a `match` in `lower_match.py`, the arms of a struct and a
tuple in `lower_aggregate.py`, the arms of an array in `lower_arrays.py`, the arms of a
call and of an interpolation in `lower_calls.py`, a value before its place in
`lower_values.py`, the view locals and their regions in `lower_views.py` and the facts of a
declaration in `lower_signature.py`), the drop
placement of 8.10 (`drops.py`, the one module that builds a `Drop` or a `DropIfSet`, the
drop of the old part of a field write or an element write included; gate:
`tests/unit/test_slir_drop_placement_is_one.py`), the verifier of 8.13 (`verify.py`,
`verify_calls.py`, `verify_arrays.py`, `verify_flow.py`, `verify_regions.py`, `verify_loans.py` and
`verify_rules.py`), the checks of a move and of a view (`borrowck/`, 8.6, 8.13) and the
printer of `--dump-slir`
(`printer.py`). Every class is a slotted dataclass, and every statement and terminator has
a required `span` (gate: `tests/unit/test_ir_nodes_are_slotted.py`). The borrow pass
gives each body that it finished to the SLIR stage of its unit (`SlirStage`), which queues it.
After the body passes of every unit and every copy, the analysis lowers each queued body that
the gate lets lower (`gate.py`), so the answer does not depend on the order of the units or of
the bodies. An error of a whole-program stage before the per-unit loop (all but `docs`) stops
every body. Any other error stops the body whose declaration holds it (a copy has the spans
of its template, so an error of the template stops each copy), and each body that depends on
a declaration with an error outside its bodies (`depends_on`: the declarations that the body
names, the callees that typecheck resolved, and the types that the body holds). A constant or
a `var` whose initializer names a declaration with an error has an error too, to a fixed
point. A path fault at the name of a declaration (CE0107, CE0159, `BODY_FAULTS_AT_THE_HEADER`)
is a fault of its body only: it stops that body and its copies, not the callers. An error with
a code of the checks on SLIR (`SLIR_CHECK_CODES`, `borrowck/__init__.py`) is no error for
the gate. Template checks lower first: a fault of the check refuses the template. A template
check body lowers to a check-only function (`check_only`): its symbol is its name, a type
parameter in it is an owning type with an unknown drop, a value pack parameter has the type
`peek Ts`, which owns nothing, and an `Expand` is a header that ends in a
`Choice` of the body and the exit, with the binder a view local in a region over the pack.
`SlirProgram` keeps it apart, and the emitter and the dump never get it. The stage makes one `SlirFunction` from the body and its three
side tables, and `SlirProgram` keeps the outcome of each body, keyed by the `DeclId` of the
body. The symbol, the unit and the return type of the function are facts of its declaration
(6.4). The unit is the declaring unit. A function that has none (a lifted lambda) goes into the module of the unit that holds its
body. The body of an extension method or of a static is a function like any other: its
receiver is `_1`, with the convention of its `self` (8.3), its declared parameters come
after it, and a static has no receiver. Its symbol is `extension_decl_symbol` (8.6), and
its name is the written name `<type>.<method>`.

**The body of a generic instance.** An instance is one body (9.1). It comes from
`monomorphize`, from a late request of `typecheck` (7.3), or from the copy fixpoint (9.2).
SLIR lowers it as it lowers each other body: one time, at the end of the stage chain of its
copy (`SlirStage.lower_body`). So an instance that the fixpoint cuts lowers after the
per-unit loop, in the order of the fixpoint. No stage keeps an instance body back to lower
it later. The function goes into the module of its declaring unit: the unit that declares
the template (`home_unit`, which `declaring_unit` reads). Its symbol is `function_symbol`
of the instance name and that unit. So the identity of an instance is its unit, its name
and its type arguments, and the instances of two units are two symbols. The row of the
instance in the function table (`funcs.by_unit`) is written when the copy is placed
(`generics/synthesis.py`), before any caller lowers: the `Direct` callee of a caller and the
verifier find it (8.13). The printer and the emitter list the instances of a module by
symbol: the copies of a unit are in the order of their names (9.2), never in the order of
the fixpoint. Three more rules apply:

- a lambda in an instance body is cut one time for each instance, and the symbol of its
  function has the symbol of the instance as its prefix;
- a copy that a pass refused, and a copy of a template that a pass refused, never lower;
- an `Expand` of an instance never reaches SLIR: `monomorphize/unroll.py` unrolls it (4.5).

The dump lists the copies of a unit by name (`LoweredUnit.copies`), and the emitter defines the
written functions of a unit in source order, then the instances by name. The functions of the
lambdas of a body come with the body (`SlirFunction.lifted`), each with internal linkage in the
module that defines the body, so each module holds its own copy. The body of a pack instance has no
`Expand`, and a block ends at the first statement that ends every path (`reached_statements`, 7.2).

**The body of a `Drop` implementation.** `fn drop(poke self) ~` lowers as a method body: its
receiver is `_1` with the convention `Inout`, its symbol is the perk symbol of
`extension_symbol` (`semantics/generics/name_mangling.py`). No row of the function table
names it. No SLIR statement calls it. A `Drop(place)` of a type
of the `Drop` set goes to the destroy seam, which calls that symbol FIRST and then drops the
owning fields (`drops_of`, the one reader of the `Drop` set in the backend). The verifier
needs no new rule for it. The body of every other perk method lowers in the same way (see
below). The stage finds the implementation of the body in the perk table
(`perk_impl_of`, `semantics/slir/lower_signature.py`), and the symbol is
`method_symbol` of the target with no unit, the symbol that the declaration round of the
backend gives the method. A body with a receiver that the perk table does not hold is an
internal error (CE0000), never a free function. The SLIR of a body that holds a value of
the type has a `Drop(_n)` of the value at each point where a value of any other owning type
drops: the scope exit in reverse declaration order, the path that does not move it, the old
value of a rebind. A value that a call takes drops in the callee, and a field take spends
its receiver whole, so `drop()` of the receiver does not run.

**The body of a perk method.** The body of every method of a perk implementation lowers as
the body of `drop` does: a method body, its receiver `_1` with the convention of its `self`
(8.3), its declared parameters after it, and the perk symbol of `extension_symbol` as its
symbol. A call of it is a `Method` callee (7.6), which lowers to `Direct` with that symbol
(8.6). The declaration says that a body is a perk method: the stage reads the perk
implementation that holds the method (`perk_impl_of`). It never reads the shape of the body.
The verifier finds the declared parameters of the callee in the same table, by the perk
symbol, with the receiver first (`declared_params`).

A construct that the lowering does not handle is an internal error (CE0000,
`raise_internal_error`). The dump prints the SLIR of each function that the
lowering finished.

**An initializer body.** The SLIR stage does not lower the initializer body of a constant or
a `var` (6.3). The body gives `typecheck` and `borrow` a SHIR node to check, and nothing
more. The value of the constant is the value of the constant evaluator (9.5). The builder of
the declaration table folds it, and the `GlobalDecl` of the constant holds it (6.3). The
backend makes the global of each `var` from that value, in its declaration round
(`codegen_llvm.py`, `_emit_global_constant`), and names it with the symbol of the record
(`global_symbol`, `unit_symbols.py`). This is the one path of a global: no SLIR function
makes the value of a global, and the dump shows no function for an initializer. A `var` is
defined in the module of its unit, and declared in each other module, so a body of any
module reads and writes it by address: the emitter finds the global of a `Global` place by
its symbol (`values.global_address`), and a symbol that the module does not hold is an
internal error.

A `const` has NO global of its own (#1513). A body reads a whole constant as a `Const`
operand (8.5), and a part of it (`TABLE[i]`, a field) through the place `Static`, from the
private global of its VALUE (`.const.<digest>`, `values.static_address`), which a module
makes only when a body reads it. No instruction addressed a global of the `const`, so the
round does not make one. The round still CHECKS each `const`, in every module: a constant that the
evaluator gives no value and a constant with no type are internal errors. The module of the
unit of the constant also CONVERTS the value through the converter of 8.5 and keeps no
result. That conversion is not only a check. A function value in a constant takes the
address of the thunk of its function (`closure_constant`), and the function can be private
to its unit: the module of that unit makes the thunk and exports it, and a module that reads
the constant declares it. With no conversion in that module, a program that reads a
constant of a private function in another unit does not link. The string data of the
conversion goes in no global (`_unstored_string`). So the round makes a global for each
`var`, checks each `const`, or raises an internal error; it never drops a check. A struct
value and an enum value go through the converter of 8.5, and so does an array value, also
in a payload or a field. Every fault of the round is an internal error: a constant that the
evaluator gives no value, a constant with no type, a scalar of a type that has no LLVM
constant, and a value that the converter of 8.5 cannot write.

**The emitter.** The package is `backend/slir/`, and it follows the backend rule: free
functions, and one state object for each function (`FunctionState`: the codegen, the
storage of each local and the LLVM block of each `BlockId`). The stage entry
(`emit_function`) takes `codegen` first and makes the state; every other function of the
package takes the state first and reads the codegen from it, so one route reaches it. The
declarations of a module come from the declaration table (6.3). Each body comes from the
`SlirFunction` of the analysis, keyed by the `DeclId` of the body that its record holds:
`codegen_for` hands the SLIR of the program to the backend (`SlirBodies`), and a body that
has no `SlirFunction` there is an internal error. There is no fallback to the AST body
emitter. A REUSED bundled stdlib unit (`semantics/unit_reuse.py`) has no SHIR body and no
`SlirFunction`: its body passes did not run. The pipeline builds no module for it and links
its object from the per-user cache; the declaration table still holds its declarations, so
the other modules declare its symbols. The emitter defines the LLVM function that the declaration round made for the
symbol. One function derives the symbol of a body (`function_symbol`,
`semantics/unit_symbols.py`): the definition, the callee of a `Direct` call, the declaration
round and the verifier all read it. The body of an extension method or of a static has its
own one function, `extension_decl_symbol` (`semantics/generics/name_mangling.py`), over
`method_symbol`, which the callee of a call and the verifier read too. The body of `main` is
`user_main`, and the C `main` that calls it stays a helper of the backend. Every local is a
slot in the entry block (`entry_alloca`), except an `InGuaranteed` or an `Inout` parameter,
whose local IS the incoming address (8.3); a value parameter is stored into its slot at the
entry, and `return` loads `_0`. A `T[N]` of more than 64 bytes is copied from the incoming
address into its slot, and `return` copies `_0` into the answer slot of the caller; the one
signature rule is `call_signature` (8.7). A signature that does not agree with the conventions or with
the type of `_0` is an internal error. `StorageLive` and `StorageDead` emit nothing. An
operator calls the value half of its emitter family, which takes LLVM values (9.7), and a
comparison of two strings calls the string relation of that family. A comparison of two
enums or two structs of one type (a tuple is a struct) calls the contract seam
(`emit_contract_relation`, `backend/expressions/operators.py`): `==` and `!=` read the `Eq`
contract, the order operators read the `Ord` contract, an implementation of the perk first
and else the derived one (`emit_value_eq`, `emit_value_compare`). The operand of any other
operator is an integer, a float or a `bool`, and any other operand type is an internal
error. `SwitchInt` with `otherwise: None` goes to a block that holds `unreachable`.

Each family of the backend gets LLVM values and semantic types, never an AST node (9.7).
Every family takes operands, and no
module of the backend imports the AST (gate: `tests/unit/test_backend_imports_no_ast.py`). A
`Str` constant comes from the string constant seam and owns no heap (owned flag 0). `Copy`
and `Move` both load the value: a `Move` emits no code of its own, because lowering placed
every drop. `Drop` goes through the one destroy seam (`emit_value_destructor`). A string
frees its buffer only when its owned flag is set. An enum goes to the destroy half of its
lifecycle handler, and so do a `List@(T)`, a `HashMap@(K, V)` and an `Own@(T)`, which free
what they hold and then their buffer. A type of the `Drop` set calls the symbol of its
`drop()` first, and then drops its owning fields (see the body of a `Drop` implementation above).
`DropIfSet` loads its flag and drops only while the flag is `true`.
An enum is `{i32 tag, [K x i64] data}`: an `Aggregate` of a variant goes through the enum
emitter with one value for each payload, which the emitter writes at the offsets of the
layout authority (a constant `Aggregate` goes through the converter of 8.5), `Discriminant`
reads the tag as an `i32`, and the place `Field(Downcast(p, v), i)` is the address of
payload field `i` at the offset that the one layout authority gives
(`TypeSizing.payload_field_offsets`). A struct and a tuple are an LLVM struct of their
fields in the declaration order: an `Aggregate(AggStruct)` or an `Aggregate(AggTuple)` goes
through the struct emitter (`emit_struct_value`, `backend/types/structs.py`) with one value
for each field, and the place `Field(p, i)` of a struct or a tuple is the GEP of field `i`.
The emitter reads the semantic type of the place, never a layout match. One check holds
each `Aggregate`: a variant is a variant of its enum, a struct value is of a struct type
with one part for each field, and the semantic type of each part is the type of its
payload field or its field (not only the LLVM type); at a field of a reference type it is
the referenced type, because the part is a place (8.9). A part that does not agree is an
internal error. The check is one function for each kind (`checked_variant`,
`checked_struct`, `backend/constants/enum_initializers.py`): the rvalue calls it, and the
converter of 8.5 calls it for each variant and each struct of a constant, at every depth,
so a constant in a body and the check of a `const` in its declaration round go through the
same check. A `Builtin`
call of an intrinsic goes through one row of `INTRINSICS` (`intrinsics.py`), which evaluates
every operand before the family emits: `interp` appends each part to one string
builder (a string part as its bytes, any other part as its string form, `emit_value_fmt`)
and answers a fresh owned string, also for one string part; `print` and `println` of a
string, an integer, a float or a `bool` call the print emitter. The print of a value that
prints by its `Display` form calls `emit_value_to_str` (8.6), writes the string and frees it
through the destroy seam. A `Builtin` call of a `BuiltinMethod` goes to one
row of `METHOD_FAMILIES` (`backend/slir/methods.py`), by the family of the method. The
receiver is the first operand, and every operand is evaluated before the family emits. The
family keeps its emitters and gives them the operand values (9.7). The primitive family, the
`string` family, the `result` family and the `maybe` family have a row. A family with no row
is an internal error. Each operand of a call of the `result` or the `maybe` family is `Guaranteed`
(8.3); any other convention is an internal error. Each method that the row of the family
emits (`is_ok`, `is_err`, `is_some`, `is_none`) takes only the receiver and answers a
`bool`. `realise` and `err` reach no family: they lower
as `expect` does, to a switch on the tag (8.9), and the copy of an owning value is a `Clone`
on its own path. The `Clone` rvalue has ONE emit arm, over `copy_out` (the one deep-clone
entry of `backend/ownership.py`), and no family calls `copy_out` for `realise` or `err`.

A SLIR shape that the emitter does not handle is an internal error (CE0000, through
`FunctionState.unhandled`, `backend/slir/state.py`), at the span of its statement or
terminator. It comes before any output: the incremental path builds the module of every
unit before it writes the first object, so no object, no binary and no `.ll` text is
written.

### 8.3 Conventions

```
Convention = Owned          # `nom`     -- the callee frees
           | Guaranteed     # default   -- caller owns, callee borrows, by value
           | InGuaranteed   # `peek`    -- by address, read-only, many at once
           | Inout          # `poke`    -- by address, read-write, exclusive
```

`typecheck` resolves the mode once, per argument, through `param_modes.py` and into
`TypeckResults` (7.3), and SLIR lowering writes that answer into the call. That is the first
goal of section 2, applied to the call boundary.

An `InGuaranteed` or an `Inout` parameter is by address, and its local is the place of the
caller: lowering reads it and writes it as an ordinary local (`copy _1`, `_1 = ...`), and
the convention tells the emitter that the local is an address. So a rebind through a
`poke` parameter writes `_1` (8.10, rule 6). An argument with one of these conventions is
the operand `copy <place>`, and the emitter passes the address of the place. An address
local (8.2) follows the same rule: a `let peek` or a `peek` binder is read as an
`InGuaranteed` parameter is, and a `let poke` or a `poke` binder is read and written as an
`Inout` parameter is.

A `Guaranteed` parameter is by value, and the emitter stores the incoming value into the
entry slot of its local unchanged (`_open`, `backend/slir/emit.py`). So a borrowed `string`
parameter keeps the `owned` bit of the caller's value, and the callee does not clear it.
No code reads that bit in the callee: SLIR never drops the value of the caller (8.10,
rule 5).

**The rebind of a borrowed parameter.** A `Guaranteed` parameter is storage of its own, and
it is rebindable (`s := v`). It starts NOT OWNED: the callee owns nothing of the value of
the caller. A rebind does not drop the old value when the callee does not own it, stores
the new value, and makes the local owned. At each exit, an owned local drops. On the
straight line the state of rule 3 (8.10) is exact; where a path that rebound the parameter
and a path that did not meet at a join, the parameter gets a flag (rule 4). So the callee
never drops the value of the caller and never copies it at the entry. An `InGuaranteed`
parameter is a view, and `borrow` refuses its rebind. An `Inout` parameter keeps rule 6
through the pointer: the callee writes the place of the caller.

**The receiver of a built-in method.** The receiver is the first operand of the
call (8.6). Its convention comes from ONE partition of the families of
`METHOD_TYPE_REGISTRY`, in `semantics/method_effects.py`. Each family that a `Builtin` call
can name is in exactly one of three sets (gate:
`tests/unit/test_method_mutation_is_one_fact.py`); `derived_clone` is not such a family
(see below):

- **Only reads** (`RECEIVER_READ_FAMILIES`: `primitive`, `string`, `function`,
  `foreign_ptr`). No method of the family changes or consumes its receiver. A store of the
  `foreign_ptr` family writes the C memory that the pointer points to, not the `ptr`. The receiver
  is `Guaranteed`. One row of the string family is the exception: `concat_in_place`
  (`CONCAT_IN_PLACE`), the call of the concat peephole (8.9). Only SLIR lowering makes it,
  and no program can name it: it is no method of `METHOD_TYPE_REGISTRY`. It writes its
  receiver (`Inout`) and reads its one argument (`Guaranteed`).
- **Read or write** (`EFFECT_FAMILIES`: `array`, `list`, `hashmap`, `own`). The rows of
  `METHOD_EFFECTS` tell what a method does to its receiver and to its arguments, and they
  give both conventions, per method, with ONE rule for the four families. The receiver of a
  method whose row `mutates` (`push`, `insert`, `pop`, `truncate`, `fill`, `swap`, ...) is
  `Inout`, a write of its place. The receiver of each other method (`len`, `get`,
  `contains`, `s`, `clone`, ...) is `Guaranteed`: a read. An argument of a method whose row
  `consumes_args` (a container insert: `push`, `insert`) is `Owned`, because the container
  takes it by position with no marker. The index of `insert` on an array and on a `List`
  only gives a position, so it is `Guaranteed`; only the value is `Owned`
  (`POSITION_ARGUMENTS`). `insert` on a `HashMap` takes its key and its value `Owned`,
  because the map stores both. Each other argument is `Guaranteed`, the key of a lookup
  too. `alloc` of an `Own` takes its value `Owned`, and `destroy` writes its receiver.
  A family of `RULED_EFFECT_FAMILIES` has a read-or-write partition of its methods. All four
  families are in it (`array`, `list`, `hashmap`,
  `own`), so every call of an effect family has a receiver rule.
- **Consumes** (`CONSUMING_RECEIVER_FAMILIES`: `result`, `maybe`). The family has a
  `nom self` method, so the answer is per method. The receiver of a method that declares
  `nom self` (`map_err`, `or_err`) is `Owned`: a consuming use (7.9). The receiver of each
  other method of the family (`is_ok`, `is_err`, `err`, `is_some`, `is_none`, `realise`,
  `expect`) is `Guaranteed`: a read. The source of the answer is the `self_mode` of the
  signature row of the method. `BuiltinModes` reads it, and `MethodFamily.callee` writes it
  into the callee (`BuiltinMethod.nom_self`). So `realise` and `expect` read a named
  wrapper: the wrapper stays usable after the call, and the lowering copies an
  owning payload out of it with a `Clone` (8.9).

The `derived_clone` family is in no set of the partition and has no row of `METHOD_FAMILIES`:
`x.clone()` is never a `Builtin` call in SLIR, because it lowers to the rvalue `Clone`
(8.7). One deep copy has one seam. The refusal of `.clone()` on a type that declares a
resource stays in `typecheck`. The families of the contract calls, `derived_hash`,
`array_hash` and `contract`, follow the same rule: they are in no set, each operand of
their call is `Guaranteed`, and they have no row of `METHOD_FAMILIES`, because SLIR lowering
makes each call an intrinsic (8.6).

One function gives the convention of a receiver: `receiver_convention`
(`semantics/method_effects.py`). One function beside it gives the convention of each
argument of a built-in method or of a container static: `argument_conventions(family,
method, count)`, from the same row of `METHOD_EFFECTS`. `typecheck` writes the argument
rows of a `Builtin` call from it, as it writes them for a free call (7.3), and the verifier
reads the same function for a `Builtin` callee (8.13). A container static of
`BUILTIN_STATICS` has the mode of its argument in its row: `Own.alloc` takes its value
`Owned`, and `List.with_capacity` takes its count `Guaranteed`. For a family in no set,
`receiver_convention` is an internal error: there is no default convention. The
`borrow` pass reads a `Guaranteed` receiver. An `Owned` receiver is a consuming use (7.9).
SLIR lowering writes the answer as the convention of the first operand.

**`or_err` and `map_err`.** Over an owned receiver, `or_err` is an ordinary `Builtin` call
with an `Owned` receiver, and the `??` after it is the ordinary `Try`. Over a borrowed
`Maybe` whose payload owns, `m.or_err(nom e)??` reads THROUGH the `Maybe`: `borrow` takes
the receiver as a borrowed view with no error only as the operand of a `??` (7.9), and
refuses it in any other position ([CE2522](../error-catalog.md#ce2522)). A `Result` built
from a borrowed payload would hold a view in an owning aggregate, so the pair `or_err` and
`??` over a borrowed receiver lowers as ONE named shape with no call and no `Result` value
(8.9). `map_err` always takes an `Owned` receiver: on a borrowed owning `Result` it is
[CE2411](../error-catalog.md#ce2411), with the help `r.clone().map_err(f)`.

`borrow` reads the `Owned` receiver of a built-in method first, and takes it
after the arguments (`_take_builtin_receiver`, `passes/borrow/calls.py`), as it takes the
`nom self` receiver of an extension method (`take_receiver`): a named owning receiver
moves, and a later mention is [CE2435](../error-catalog.md#ce2435), which names the method;
a plain one is copied (`ADOPT`). The read-through is a fact of the shape of the call and of
its receiver: `read_through_call` (`passes/borrow/reads.py`) answers the receiver of a call
whose signature row `reads_borrow_through` and whose receiver type owns, and
`read_through_receiver` (`passes/borrow/consume.py`) adds that the receiver is `BORROWED`.
Such a receiver gets its `REJECT` row with no error. The operand of each `??` that the walk
entered is in `try_operands`, and a read-through call outside that set is CE2522. A `??`
over a read-through `or_err`, and a `??` over a `??` that reads through, have the
provenance `BORROWED` (`reads_through`), so the `let` of the payload is a view, and the
walk to its owner crosses the `or_err` (`loans.owner_of`). The completeness check takes the
`Owned` receiver of a built-in method as a consuming use, and the receiver of a
read-through `or_err` under a `??` as a borrowed view. In SLIR, an owned `or_err` or
`map_err` is a `Builtin` call with an `@owned` receiver, and the emitter row of the
`result` and the `maybe` family (`backend/slir/methods.py`) gives the value and the type of
the receiver and of the argument, and the type of the destination, to
`emit_maybe_signature_method` and `emit_result_signature_method`. On the `Some` path of an
`or_err`, the emitter destroys the error value.

### 8.4 Places and operands

```
Place    = Local(id: LocalId)
         | Global(symbol: str, ty: Type)      # a unit-level `var`, and its type
         | Static(Constant, ty: Type)         # the read-only home of an aggregate constant
         | Field(Place, index: int)
         | Index(Place, Operand)              # an element of a `T[N]`, a `T[]` or a
                                              # `List@(T)`; `s[i]` of a `string` is a
                                              # `CharRange` of `i..i+1` and a
                                              # `CharDecode`, not an `Index`
         | Downcast(Place, variant: str)      # narrow an enum to one variant
         | Deref(Place)

Operand  = Copy(Place)     # the value is PLAIN, or the source is a borrow
         | Move(Place)     # ownership transfers; the source is dead after this
         | Const(Constant)
```

**The `Copy` / `Move` distinction is the point.** `classify()` runs once, in the `borrow`
pass, and lowering writes its answer into the operand. Nothing derives it again, so the
ownership rule runs one time (section 1), and no internal error guards a missing note.

`Downcast` exists because a `match` arm and a `??` both read an enum payload, and reading
one is valid only under a known variant. The worked example in 8.11 shows it.

Two kinds of lowering make a `Deref`: the pointee of an `Own(...)` pattern is the place
`Deref(Field(place, 0))`, the pointer field of the `Own@(T)` read through (8.9), and a slot
of a container is `Deref(Local(address))`, where a call wrote the address (8.6). A
by-address parameter (8.3) and an address local (8.2) are read and written as ordinary
locals, and the emitter knows that their storage is an address. So a capture in the body of
a lifted lambda is the place `Field(_1, k)`: the environment `_1` is an `InGuaranteed`
parameter (8.7, 8.9). In the code it is `Capture`, a `Field` that `root_of` takes as a root, so
a region over one capture does not hold another capture of the environment.

`Index` is a place, and its operand is an `i32`. An element never moves: a `Move` of a
place that holds an `Index` is refused (8.13), because the array would be left PARTIALLY
moved. An element of an owning type is dropped where it is: the write of an owning element
drops the old element with `Drop(Index(place, i))` (8.10, rule 6), and the write of an
owning field drops the old field with `Drop(Field(place, i))`. A `Drop` of a PART (a place
whose outer projection is a `Field` or an `Index`) is the one `Drop` of a place that is no
local. It reads the root local of the place, and it does not change the state of that
local: the struct still holds a value in each field, the array in each slot.

`Global` is a place, never a value to move out of: a `var` is never moved out of, and
`borrow` refuses a consuming use of one that owns a resource (`unit-storage.md`). The
declaring unit's module defines the global, and every other module declares it external.
A `Global` carries the declared type of its `var`, because no local of the function holds
it: a projection of a `Global` is typed from it, as a projection of a local is typed from
the type of the local.

**A `Global` that owns** is a place as a local is, with no scope. It always holds a
value: the declaration round gives it its value before `main` (8.2), and nothing moves out
of it. So it has no state of 8.10 rule 3 and no flag. Three rules make the difference
from a local. A read by value of a `Global` that owns is in a borrowed position (a
`Guaranteed` argument, a part of an interpolation), and it is a `Copy` of the place, as an
owning field of a local is (8.9, `Field` read): a read of the value that the `Global`
keeps, a shallow load. It is no deep copy (that is a `Clone`, 8.7) and never a `Move`.
The `Copy` is read when the call that takes it executes, so when an earlier part of the
same statement rebinds the `var` (`println("{text}{bump()}")`, where `bump()` rebinds
`text`), the read sees the new value. A read before the call would hold the old value,
and the rebind frees that value before the call reads it. A plain `var` is read into a temporary before the call (8.9, `StorageRef`),
because its old value stays valid. A by-address use (a `peek` or a
`poke` argument, a receiver, a `match` scrutinee) uses the `Global` where it is. No scope
exit and no `return` drops a `Global`, and the program does not drop it at its exit
(`unit-storage.md`). The one `Drop` of a `Global` is the drop of the old value of a
rebind (8.10, rule 6), and the one `Drop` of a part of a `Global` is the drop of the old
part of a field write or an element write. The lowering is in `slir/lower_globals.py`: the
place, the rebind, and the `Global` of an owner of a `Loan` row.

**An extern variable** is a `Global` place too. Its symbol is the link
name of its declaration (`var i32 optind = "optind"` gives `optind`), and its type is the
declared type: a number, a `bool`, a `ptr` or a `Maybe@(ptr)` (`docs/ffi.md`). The
declaration round declares it `external` in each module, and no module defines it. It is
read-only: a write is [CE5016](../error-catalog.md#ce5016) in `typecheck`, so no `Assign`
into it reaches SLIR. A read is a `Copy` of the place, and the emitter loads the global at
the moment of the read (`@optind = external global i32`, and a `load` at each read). A `Maybe@(ptr)` read tests the pointer, and NULL is `None`; a plain
`ptr` read that finds NULL ends the program with [RE2025](../error-catalog.md#re2025), as a
return does (8.6). `typecheck` writes the global row of the read (7.6). SLIR lowering makes
the read a `Copy` of the `Global` (`global_ref`, `slir/lower_globals.py`), and no
projection of it and no borrow of it: the `GlobalRef` is no place of a lowering arm, so a
`match` on it, a receiver and an operand read it into a temporary. The emitter reads a
`Copy` of a C global through `backend/slir/foreign.py`, which loads the LLVM global of
`codegen.external_vars` and converts it by the type of the `Global` place (8.6); the
address of a C global is an internal error.

**A `Static` is the read-only home of an aggregate constant.** A read of a PART of a
constant (`TABLE[i]`, `ORIGIN.x`) reads the constant in place: the lowering makes the
projection of a `Static` and copies nothing. Before this rule, each read copied the whole
constant into a temporary, so a loop over a large table copied the table at each step
(#1487). A `Static` is a root, as a `Local` and a `Global` are. It carries the `Constant`
(8.5) and its type, and a projection of it is typed from that type. `root_of` answers it,
and `locals_read` gives no local for it.

The backend makes ONE global of the module for each value of a `Static`: `private`,
`unnamed_addr` and `constant`, with the initializer of `constant_initializer` (8.5). Its
name is `.const.` and the first 16 hex digits of the SHA-1 of the initializer text. A name
from a count is wrong, and so is a table keyed on the value as Python compares it: `-0.0`
and `0.0` are equal as values, but their bytes are not. Two reads of one value in a module
find one global. The backend keeps the global of each value for its module
(`codegen.statics`), so a second read builds no initializer again. The key is the type and
the value, with each float as its bit pattern, so `-0.0` and `0.0` have two keys. The
global is `private`, so no other module sees it, and the name is a digest of the value, so
the cache key of a unit (the unit source and the interface of its closure) needs no
change.

Nothing changes a `Static`. The verifier rule "no change of a constant" (`READ_ONLY`,
8.13) refuses a write, a `Move`, a `Drop` and a `DropIfSet`, an `Inout` argument, and a
`Ref` with `poke` whose root is a `Static`. `typecheck` and `borrow` refuse the same
programs earlier (CE2096, CE2400); the rule guards the lowering.

A read of the WHOLE constant still copies it: `let u32[4] t = TABLE` and a by-value
argument make the `Const` operand, and the callee or the local owns the copy. A constant
that is not an aggregate (a `string`) has no `Static`: a read of a part of it goes into a
temporary of the statement.

The design had two forms. Form 1 is the one global of each module. Form 2 is one copy of
the constant in the entry block of the function. Form 2 copies the table once for each
call, so a small function that a loop calls still copies the table at each call. Form 1
copies it never. The code uses form 1 (`static_address`, `backend/slir/values.py`).

### 8.5 Constants

```
Constant = Int(value: int, ty: Type)
         | Float(value: float, ty: Type)
         | Bool(value: bool)
         | Blank                                  # `~`
         | Str(bytes: bytes)                      # a literal; owns no heap
         | Aggregate(ty: Type, parts: [Constant], variant: str | None)
                                                  # a const array, struct or enum variant
         | FnRef(symbol: str)                     # alone as an operand of `AggClosure`, or as
                                                  # the one part of a function-typed `Aggregate`
```

Produced by the constant evaluator on the AST (9.5) and carried through unchanged.
Only the backend turns one into an LLVM value. A scalar becomes an `ir.Constant`
(`scalar_initializer`), and a `Str` comes from the string constant seam. An `Aggregate`
becomes an `ir.Constant` through one converter (`constant_initializer`): the declaration
round of a `const` calls it too (8.2), with the `Constant` of the evaluator value
(`of_value`). The converter first runs the one check of a variant and of a struct (8.2)
over the value, at every depth. A struct or a tuple is one constant for each field, in the
declaration order; a string field is a constant string of the module. A variant writes each
payload value at the offset of the layout authority, so a constant and a run-time value of
an enum have one layout. A value that the converter cannot write after the check is an
internal error: the converter always gives an `ir.Constant`.

**The value that an integer literal holds.** `typecheck` decides it one time, and writes it
as the value row of the literal (7.3), beside the type of the literal: the one
writer of a type row (`visit.answer`) writes both, through one function (`held_value`,
`passes/types/visit/expressions.py`). At three positions the literal holds the value that its
type holds, through the one integer kernel (`integer_ops.cast`, which the fold calls too): the
operand of a `Cast` (`300 as u8` holds 44), the operand of a negation (`-128` as an `i8`: the
operand `128` holds -128), and a literal with a radix other than 10, which spells bits (`0xFF`
as an `i8` holds -1). At those positions `typecheck` checks the range by its own rule: none
under a cast, the negated value under a negation, the unsigned range of the width for a bit
pattern. At every other position `typecheck` checked that the value is in the range of the
type, so the value is carried unchanged. SLIR lowering makes the `Int` of a `Lit` from the
value row and decides nothing. The verifier rule "a constant in range" (8.13) holds the
result.

**A negated integer literal is one constant.** One predicate tells what it is
(`negated_int_literal`, `semantics/shir/literals.py`). `visit.answer` also writes a value
row for it: the value of the literal, negated and held at the type (`held_value` with
`negated`). SLIR lowering makes one `Const` operand of that row (`Lowering.operand`), and no
`Unary` and no temporary: `_7 = const -128_i8`, and `a / -2` divides by `const -2_i32`. So
`-128` at `i8` negates no `128`, which `i8` does not hold, a later check of a negation never
sees it, and the check of a division reads the divisor as a constant.

**The value of a `ConstRef`.** A `ConstRef` is a `Const` operand with any row. Lowering
reads the value row of the `ConstRef` (7.3), which holds the value of the constant (9.5), and
makes the `Constant` of that value. A string constant is a `Str`: a literal, which owns no
heap, as a literal-bound string. A `move` row on a `ConstRef` does not reach SLIR: `borrow`
refuses it with CE2436. A `Const` argument of an `InGuaranteed` parameter (`show(peek STEP)`)
has no place: the emitter stores the value in a slot of the entry block and passes the
address of the slot. An enum value is an `Aggregate` of its
enum type that names its variant (`variant`), with one part for each value of the payload, in
order; a payload value is made by the same rule. The printer writes it as the construction of
the variant: `Sign::Plus`, `Shape::Circle(5_i32)`. A struct value is an `Aggregate` of its
struct type with no variant, with one part for each field in the declaration order, and a
field value is made by the same rule. The printer writes it as the construction of the
struct: `Point(3_i32, 4_i32)`. An array value is an `Aggregate` of its `T[N]` type with no
variant, with one part for each element in order, also as a payload or a field value. The
printer writes it as an array literal: `[2_i32, 3_i32]`. The converter writes an array as
one LLVM array constant of its elements. The converter of an enum constant writes a struct
value and an array value in a payload element by element, at the offsets of the layout
authority. The constant evaluator wraps a literal that spells bits at its type, as
`held_value` does in a body (`const i8 B = 0xFF` holds -1), and it gives a value to an
initializer with a range error. A value that its type cannot hold is not lowered, so
lowering decides no value and the verifier rule holds. A private function that a constant of
its unit names is emitted, also when the constant is read in another unit. A payload of an
enum constant and a field of a struct constant can be a function value.

**The range guard.** A `ConstRef` whose value its
type cannot hold is not lowered. The guard is an internal error (CE0000,
`raise_internal_error`, `Lowering.constant`, `slir/lower.py`) with the detail "a constant
value that its type cannot hold". Only a fault of the
constant evaluator reaches it, for example a value that the evaluator gives to an
initializer with a range error. A signed constant whose radix literal fills its bit pattern
(`const i8 K = 0xff`) does not reach it: the evaluator wraps the literal at its type
(#1274, `_evaluate_int_lit`, `const_eval.py`), and a negated one wraps again after the negation
(`-0x80` as an `i8` holds -128).

### 8.6 Statements

```
Assign(Place, Rvalue, origin)
Call(dest: Place, callee: SlirCallee, args: [(Operand, Convention)], origin)  # a STATEMENT (8.1)
Drop(Place, origin)                  # RAII, unconditional
DropIfSet(Place, flag: LocalId, origin)  # the conditional move, with a REAL bool local
BeginBorrow(id: BorrowId, loans: [Place], mode: BorrowMode, view: LocalId, spine: bool)
StorageLive(LocalId)
StorageDead(LocalId)
```

```
SlirCallee = Direct(symbol: str, name: str, module: Optional[str],  # free fn, method, extern,
                  block: Optional[(unit, alias)])        # conversion, stdlib function
           | Builtin(method: BuiltinName, types: [Type])     # an emitter family (9.7)
           | Indirect(Operand)                           # a function value: a closure

BuiltinName = BuiltinMethod                              # a row of METHOD_TYPE_REGISTRY (7.6)
            | Intrinsic(name: str)                       # `println`, `print`, `interp`, `eq`,
                                                         # `hash`, `compare`, `to_str`,
                                                         # a static `<type>.<name>`
```

The flag of a `DropIfSet` is an ordinary SLIR local of type `bool`, not a table keyed by
name. It is visible, testable and optimizable.

The place of a `Drop` is a local, or an element of an owning type (8.4). The place of a
`DropIfSet` is a local.

`BeginBorrow` makes a borrow REGION explicit: the local `view` reads the places `loans`.
[CE2412](../error-catalog.md#ce2412), a change of an owner while a view of it is alive, is
a question about a region, and a lent iterator freezes the owners of its place until its
last use (`iteration.md`, ruling 10). The pass that knows what a view reads writes it down
(the `Loan` rows of `OwnershipResults`, 7.9), as it writes `Copy` / `Move`, and the lowering
writes the rows into the `BeginBorrow`. A row also names the view local that a walk started
from, and the walk reads a copy of it (`iteration.md`, #1708, #1716). So the region of a `let`
that holds a lent iterator, and of a part of a walked item, names that local only when the value
holds its address. `view` is a view local, an address local (8.2) or a
local that holds a lent iterator. No statement ends a region: the region is open while a
later read of `view` can come. A `spine` region (printed `peek spine`) reads the length of
its loans only: the length local of a direct walk. A change of a part under its loans, which
moves no storage, does not reach it, and neither does a built-in that writes its receiver in
place (#956). The length of a fixed array is a constant, so the walk of one has its `spine` region
on the counter: a write of the whole array, a move and a drop of its owner reach it, and a write
of one element does not (#1710). A constant and a temporary have no such region.

**The loans.** A loan is a FIELD PLACE: the owner, and each step of the loan row that names
a field of a struct or a slot of an enum variant (`lower_views.loan_places`). A step that
names no such part (an element, a slot of a container) ends the place, so the place is all
of its part. A key of a map is the one exception: the step `[key]` of a row and the key of a
walk of `.keys()` give `Index(map, KEY_SLOT)`, and the slot that an `address_of` row answers
is `Index(map, ANY_SLOT)`. The two indexes are disjoint, so a write through a `poke` binder
of a value slot reaches no key (no code reads these two indexes). The rows are the closure over the views (ruling R1: a view of a whole value is
another name for it), so a view of a part of a whole view also has a loan on the name
behind the whole view. A view with no row (a temporary of a statement: the answer of a
get-out, the payload of a `??` over a borrowed wrapper, the local that a `Slice` writes) has
the field place that it reads, or the loans of the region of a view local that it reads (a
slice of a slice). At the root of a slice, and at the receiver of a call with a `peek` return, the
answer of a get-out or of a call with a `peek` return is such a view also when its type owns
nothing (`h.o.get().cells[1..3]` with a plain payload, `lower_calls.viewed_answer`): the region is
over the owner, never over the temporary that holds the answer (#1685, #1691). Any other read of a
plain answer is a copy. The region of a binder of a pattern and of a reference `let` is also
over the root of the place of its `Ref`. A view of a constant has no loan and no region: a
constant never changes.

**The check (`semantics/slir/borrowck/`).** It runs on each function and on each function
cut from its lambdas, after the lowering and before the verifier, and it is the one check of
line 3 of the borrow rule:

- `touches.py` gives each place that a statement writes, moves or frees: a write of a place,
  a `Move` operand, a `Drop` or a `DropIfSet`, an `Inout` argument, a write through an
  address local (the place of each of its `Ref`s), and a unit `var` that a call changes
  (the `var` changes row of `borrow`, which the lowering writes on the `Call` as
  `vars_changed`: the field place of the change under the `var`, and whether it frees).
- `slir/liveness.py` gives the locals that a path reads after a statement (a backward dataflow;
  a write of the whole local and its storage markers end its life). The caller says what a read
  is. For this check it is a use of the local as a value (`uses`): an operand, a place that a
  statement writes through a projection of the local, a drop of a part of it, the operand of a
  switch and the arguments of a trap. A `Drop` of the whole local is no read. The verifier
  counts each local that a statement names (`verify_flow._named`).
- `views.py` gives a `Fault` for each change that touches a loan of a view that is live
  after it, with each later read of the view that the change reaches. The loans are those
  of the `BeginBorrow`s that reach the change on a path, and the places of an address local
  are those of the `Ref` that reaches it on THE SAME path: the check keeps the facts of each
  path apart (to 16 paths into a block; past that, their union). So in
  `(poke w, v, 1) | (v, poke w, 2)` a write through `w` reaches no loan of `v`. One overlap rule
  (`places.overlaps`, with each index read as any slot, because two indexes can name one
  slot) compares the places, so a change of a sibling field reaches no view (ruling R5). A
  write of a plain part under a loan frees and moves nothing, so a view that is a descriptor
  stays, and it reads the new value. A view local of a struct, an enum or a fixed array is a
  shallow copy of its place, so a write of a plain part that is inline in that place reaches it
  (#1714). This is true for a temporary too, also of a plain struct: the struct that a `peek` call
  answers in `inner(peek g).c[1..]` (#1722). A local by address (`SlirLocal.by_address`) is no
  copy. The `Result` of a `peek T[N] | E` call holds the array inline, so a view of its payload
  reads a copy (#1721). `copies.py` says which views hold such a copy, and which views read one (a slice of an
  inline array of the view, a walk of it, a reference to a part of it, the answer of a method that
  takes it by address). A view with a name reads its whole place; a temporary reads the parts that
  the function reads in it. A temporary of a plain value with no reference in it is a complete copy
  (`Copies.complete`): a `var` change by the body of a called function is no change of it (#1725),
  and a change that the statement itself makes (a `poke`, a move) is one. The module follows each
  view to the place that it was written
  from. The answer of a call names no place, so there it compares types: a part of the loan stands
  for the answer, or for the payload of a `Result` (`ok_payload`), when it has that type, and a
  part of a type that the read value holds inline is a copy too. A
  statement that writes the whole view, and a write through the address local of the region
  itself, are no change of that view. A view has ONE fault, at the first change that reaches it
  in the order of the blocks: a later change of the same view gives no second fault, but a move
  of another owner of the view does (#1637). A change of the place behind an address local is
  one change of one owner, the place, and no change of the local too. A second reference beside
  a live one is a fault of this check too (`borrowing.md`, 3b).
- A call that takes a `var` by address (`peek` or `poke`) while its body changes the `var` by its
  name is a `Fault` with no view (`views._changed_while_taken`): the callee reads or writes the
  `var` through its argument during the change. A `Guaranteed` argument of a `var` that owns
  reads the `var` where it is, so there a change that frees the storage is a fault. A plain one
  goes into a temporary first.
- `storage.py` gives the local storage that each view holds an address in: a slice of a fixed
  array that is inline in a local, a `Ref`, and the answer of a call that takes such a place by
  address. A loan does not say this: it names the owner of what the view reads, and the local can
  be a copy that owns nothing. A slice of a `T[]`, of a string and of a `List@(T)` points at the
  heap, so it holds the addresses that its base holds. A forward dataflow keeps the addresses of
  each view at each point, met by union, and the `StorageDead` or the `StorageLive`
  of a local ends each address in it. The answer of a call can hold an address of an argument
  only when the regions of the answer name an owner of the argument. A lent iterator is not judged.
  `views.py` gives a `Fault` when the storage starts again (the next round of a loop)
  while a view of the earlier value is live (#1685). The value of an element of an array or of
  a slice owns its storage, so a string or a `T[]` taken out of an element holds no address in
  the array; a slice of an element that is a fixed array does.
- `report.py` gives ONE CE2412 for each change, at the change, with a note where each view
  borrows and at each read (#1443, #1640). A view that no `let` names is a read of a place by a
  later reader of the statement (#1408): it has one note, at the place, with its reader. The text of
  the change comes from `origin`, the
  source form that the lowering writes on `Assign`, `Call`, `Drop` and `DropIfSet`
  (`ChangeOrigin`): no rule reads it.

A function with a fault goes to no verifier, and the program records no function of it.
The emitter emits nothing for `BeginBorrow`, as for `StorageLive`.

`Builtin` is a call to a per-type emitter family (9.7). The backend expands it with the
existing emitter, which receives LLVM values for the operands and no AST node.

An `Intrinsic` callee of SHIR (7.6) has no row of `METHOD_TYPE_REGISTRY`, so it lowers to
`Builtin(Intrinsic(name), types)`: `types` holds the type of each operand, and the
printer writes it as `builtin println@(string)`. An interpolation lowers to the intrinsic
`interp` (8.9).

A `BuiltinStatic` callee of a primitive type name lowers to the intrinsic of its written
name, `Builtin(Intrinsic("f64.from_bits"), types)`, and its one operand has the convention
of its row: `f64.from_bits` and `f32.from_bits` read a `Guaranteed` integer and answer its
bits as a float; `string.from_bytes` takes an `Owned` `u8[]`, and the buffer of the array
becomes the buffer of the string, with no copy (#1091), so the array has no drop after the
call. The emitter checks the bytes as UTF-8 and builds the `Result` of its destination:
`Ok` with the ASCII bit of the scan, or `Err(Utf8Error.Invalid(offset))` after it frees
the buffer. A `BuiltinStatic` callee of a built-in container lowers the same way
(`Builtin(Intrinsic("List.new"), types)`), each operand with the convention of
`argument_conventions`, and its destination is a fresh owning local that the drop
placement drops (8.10). The emitter reads the instance that the static builds from the type
of the destination. `List.new` and `List.with_capacity` go to the rows of the `List` table
that are statics, with no receiver; `List.new` builds the empty container `{0, 0, null}`,
`HashMap.new` allocates its first buckets, and `Own.alloc` takes its value `Owned`.

The test of a string arm of a `match` lowers to the intrinsic `eq`, the value equality: two
`Guaranteed` operands of one type, `types` holds that type for each operand, and the
destination is a `bool` local. The backend expands it with the contract seam `emit_value_eq`
(9.7), so the equality of a type has one home.

**A contract call.** `x.hash()`, `x.eq(y)`, `x.compare(y)` and `x.to_str()` of a struct, an
enum or an array lower to `Builtin(Intrinsic("hash" | "eq" | "compare" | "to_str"), types)`:
`types` holds the type of each operand, and each operand is `Guaranteed` (the receiver, and
the other value of `eq` and `compare`). `eq` is the intrinsic of the test of a string arm
too. The print of a value that prints by its `Display` form is a call of the intrinsic
`println` or `print`. The emitter calls the one seam of each: `emit_value_hash`,
`emit_value_eq`, `emit_value_compare` and `emit_value_to_str` (the print calls
`emit_value_to_str`). Each seam takes an implementation of the perk first (terminal), then
the derived function, then the primitive rule. So no contract call is a `Builtin` call of a
`BuiltinMethod` in SLIR (8.3).

A `Builtin(recv, BuiltinMethod)` callee of SHIR lowers to `Builtin(BuiltinMethod, [])`: a
method has no operand types in the callee, because each operand is a place or a constant
that has its own type. The receiver is the FIRST operand of the call, and it comes before
the arguments in the order of evaluation. Its convention is the answer of the receiver
partition (`receiver_convention`, 8.3). A family with no answer is an internal error in `typecheck`
or in `borrow` first, and its call in lowering is the internal error CE0000 too, never a
`Guaranteed` receiver by default. The printer writes the call as
`builtin string.len(copy _1 @guaranteed)`. A method that answers a `string` writes it into a
fresh owning local like any other call, and the drop placement drops it (8.10). The emitter
gives each family the value of each operand, in order (9.7). The `array` family takes the
ADDRESS of its receiver instead, for an `Inout` receiver and a `Guaranteed` one alike: the
storage of the place, or a new slot that holds a constant (`operand_address`). It reads
the length, the capacity and the data of the array when it runs, after the last argument,
so a receiver is read after an argument that changes it, and an element receiver is
evaluated one time. `get`, `first` and `last` of an array answer a view
(`answers_view`): over an owning element the answer goes into a view local of the receiver,
as for a List. `pop` and `remove` move the element out into a fresh `Maybe`, which owns it.
The bulk copies (`extend`, `extend_range`, `s`, `ss`), `fill` and `resize` borrow their
source and write a copy of an owning element into each slot over `copy_out`; `truncate` and
`clear` drop each slot that they remove. Four methods are the exceptions, and each lowers to no
call: `expect`, `realise` and `err` of a `Result` or a `Maybe` lower to a switch on the tag,
as an `assert` does (8.9), and `clone` of any type lowers to the rvalue `Clone` (8.7).

The `list` family takes the ADDRESS of its receiver in the same way. Its rows are
`LIST_EMITTERS` (`backend/generics/list/`): each row takes the address of the List, the type
of the List and the value of each argument (`emit_with_operands`,
`backend/generics/container_table.py`), so `push`, `get`, `reserve`, `contains`, `index_of`
and `index_of_from` read the List after an argument that changes it. No row evaluates an
argument: the element of `push` and of `insert` is an `Owned` operand, an index is an `i32`
value, and a needle is a `Guaranteed` operand. `first` and `last` hold their index rule in
the emitter (`0`, and `len - 1`, which the bounds check of an empty List refuses). `get`,
`first` and `last` answer a view (`answers_view`); over a plain element the destination is
an ordinary local and the answer is a copy (8.9), and over an owning element the answer is
a view (8.2) of the receiver. The name of a static called on a
List value (`xs.new()`) answers `~` and builds nothing. The `iter()` producer makes a lent
iterator in `borrow` (`passes/borrow/iterators.py`).

The `hashmap` family takes the ADDRESS of its receiver in the same way. Its rows are
`HASHMAP_EMITTERS` (`backend/generics/hashmap/`), over operands (`emit_with_operands`): the
key and the value of `insert` and of `get_or_insert` are `Owned` operands that the map stores as
they are, and the
key of `get`, `contains_key` and `remove` is a `Guaranteed` value. Each lookup and each
insert walks the buckets through the one probe loop (`emit_probe_loop`,
`backend/generics/hashmap/probe.py`) after the last argument, so an argument that changes
the map comes first. An insert of a key that the map holds drops the old key
and the old value of the entry, and then stores the two new ones. `get_or_insert` has the same
probe (`_emit_find_or_store`), but for a key that the map holds it drops its two operands and
keeps the entry; it answers a view of the value slot. `get` answers a view
(`answers_view`): the entry stays in the map, and over an owning value the destination is
a view local of the map. `remove` moves the value out into a fresh `Maybe`, which owns it,
and drops the key of the entry. `free` drops each entry and keeps an empty map, `destroy`
drops each entry and keeps no buckets, and `rehash` moves each entry into new buckets.
`HashMap.new` goes to the static row of the table. The producers `keys`, `values`,
`entries` and `pairs` make a lent iterator in `borrow`.

**The `address_of` rows.** A reference into a slot needs the address of the slot, and the public
method answers its value. So `address_of.<name>` is the row that answers the ADDRESS of the slot
that the method `<name>` reads: `address_of.get_or_insert` of the `hashmap` family. Only SLIR
lowering makes it (`method_effects.address_row`), and no program can name it. It has the
conventions of its method, and its destination is a hidden local of the block with the type
`PointerType(V)` (`lower_views.address_local`). The reference is `Ref(Deref(address), mode)`.
The get-outs of a slot (`method_effects.SLOT_GET_OUTS`: `get`, `first` and `last` of the `array`
and the `list` family, and `get` of the `hashmap` family) have such a row too, for a `peek` or
a `poke` binder of a `match` (8.9). It answers `Maybe@(T*)`: `Some` of the address of the slot,
or `None`. Its receiver is `InGuaranteed`, as the map of a `cursor_next` row is, because the
answer points into it, and its argument is `Guaranteed`. Its destination is a temporary of the
match statement.
Lowering records the root of the map against the address local (`Lowering.walk_owners`), so that
the region of the reference is over the map too.

Four rows of the `hashmap` family are the step of a `HashMapCursor` walk (8.9), one for
each view: `cursor_next.keys`, `cursor_next.values`, `cursor_next.entries` and
`cursor_next.pairs`. This text calls each of them `cursor_next`. Only SLIR lowering makes
them, and no program can name them: they are no methods of
`METHOD_TYPE_REGISTRY`, like `concat_in_place` of the string family (8.3). A step reads
the map (`InGuaranteed`) and writes the cursor (`Inout`), a hidden `i64` slot index. It
goes from the cursor to the next slot that holds an entry, writes the index after that slot
into the cursor, and answers `Some` of the item of the view (the key, the value, the entry
or the pair), or `None` after the last slot. The destination of the call is a view local of
the type `Maybe@(item)`. For a `peek` or a `poke` binder, which only `keys` and `values`
have, its type is `Maybe@(item*)`: the payload is a `PointerType`, the address of the key or
the value in its slot, and the binder is `Ref(Deref(payload), mode)`. The emitter reads the
form from the type of the destination. SLIR lowering interns this `Maybe` (the one wrapper that
lowering interns), because no written type and no call of typecheck names it; a get-out of a slot has the same
one. It records the
root of the map against the local of the answer (`Lowering.walk_owners`), so that the region of
a binder is over the map. Its emitter keeps the one probe loop
(`backend/generics/hashmap/probe.py`) and the one counted walk
(`backend/generics/container_walk.py`), as a `linkonce_odr` function that LLVM inlines.
So SLIR does not see the bucket array, its state per slot or its layout (9.7, the door).

The `own` family takes the ADDRESS of its receiver too. Its rows are `OWN_EMITTERS`
(`backend/generics/own.py`). `get` loads the payload out of the heap block, a shallow copy
that SLIR holds in a view local of the `Own` when the payload owns (`answers_view`).
`destroy` destroys the payload, frees the block and writes a null pointer into the
receiver, so the drop at the exit of its scope, or at a rebind, finds nothing to free (the
destroy half of the lifecycle handler skips a null pointer). `alloc` called on an `Own`
value makes a new block, as `Own.alloc` does. `.clone()` is the rvalue `Clone` (8.7), whose
lifecycle handler copies the payload into a new block. `destroy` on a temporary is refused
in `borrow` ([CE2429](../error-catalog.md#ce2429)), because the write would land on a copy.

A call of a function with a `!` return (`exit`, a user `!` function, an
extern marked `!`; docs/design/never-return.md) is a `Call` whose block ends in the
`Unreachable` terminator (8.8). The declared return is the one home of the fact: the
typecheck row of the call holds it (`ResolvedCall.never_returns`), and SLIR lowering reads
it through the path predicate. Such a call is legal only as a statement (CE0164), so the
one path is `Lowering.expr_stmt`: the block of the statement ends in `Unreachable` after the
call, and the drops of the scope do not run.

An `Extern(decl, symbol)` callee of SHIR lowers to `Direct(symbol, name, block=(unit, alias))`: `symbol`
is the link name, and `name` is the name of the function with no alias. The
printer writes the call as `call @snprintf(copy _1 @inout, const 32_i64 @guaranteed, ...)`.
The declaration round declares each C function of the external table in each module, with
`var_arg` for a variadic one (`declare_user_externs`). The emitter finds the declaration of a
`Direct` callee in the external table by its link name, its name and its
`block`, the unit and the alias of its `unsafe external` block (`ExternalTable.by_link_name`).
Two blocks can declare one link name with two Sushi types that cross as one C type (CE5001),
so the block selects the declaration whose types the call marshals by. The emitter
marshals each operand at the C boundary
(`backend/slir/externs.py`): a `string` crosses as a NUL-terminated copy that
`emit_cstr_arg` makes (`backend/expressions/calls/utils.py`, the one C-string seam), and the
emitter frees each copy right after the call; a byte buffer crosses as the pointer to its
first byte, read from the descriptor at its address (`Inout`, `InGuaranteed`) or from its
value (`Guaranteed`); a value of the variadic tail gets the C promotion (a narrow integer and
a `bool` to `i32`, an `f32` to `f64`). A C function that answers `~` writes `~` into the
place of the call.

**The `ptr` world at the boundary.** The extern emitter (`backend/slir/externs.py`) is the
one seam of these rules:

- A `ptr` operand crosses as the pointer itself.
- A `Maybe@(ptr)` or a `Maybe@(string)` argument: `None` crosses as a null pointer, and
  `Some(v)` crosses as `v`, marshalled as a plain value (a `string` gets the C copy of
  `emit_cstr_arg`, freed right after the call). The emitter reads the tag and joins a null
  and the payload with a `phi` before the call.
- A `Maybe@(ptr)` return: NULL is `None`, any other pointer is `Some(p)`. A `Maybe@(string)`
  return: NULL is `None`, any other pointer is `Some` of an OWNED copy.
- A `string` return is an owned copy of the C string, never a view: the emitter calls `llvm_strlen`,
  `malloc` and `memcpy` and sets the owned field of the string to 1, and the caller drops
  the copy. A plain `string` or `ptr` return that is NULL ends the program with
  [RE2025](../error-catalog.md#re2025). The emitter reads the return before it frees the
  C copies of the arguments, because C can answer a pointer into one of them (`strchr`).
- `errno()` is an intrinsic (a row of `INTRINSICS`): one call of the platform function
  (`__error` on macOS, `__errno_location` on Linux) and a `load` of the `i32`. Lowering keeps the
  source order, so a read of `errno()` directly after the failed call sees its value.

The `foreign_ptr` methods (`p.load_i32(off)`, `p.store_i32(off, v)`, `p.to_string(off)`,
...) are a `Builtin` family with its own arm in `typecheck` (7.6) and the receiver rule
"only reads" (8.3): the receiver is a `Guaranteed` scalar. `to_string` answers an owned
copy (`ADOPT`), and `load_ptr` a `Maybe@(ptr)` with NULL as `None`. The emitter family
takes the values of the operands (9.7): the row of `METHOD_FAMILIES` calls
`emit_foreign_ptr_method` (`backend/slir/foreign.py`). It makes a `gep` of the byte offset
on the `i8*`, then a load or a store of the width of the method, with `align 1`;
`offset` answers the address, and `to_string` copies the C string there. The answer
of a C function, the read of a C global and `load_ptr` go through the one set of boundary
rules in `foreign.py`; the extern emitter reads a `Maybe` payload through the one payload
layout (`enum_utils`).

A `Method(recv, decl, receiver)` callee of SHIR lowers to `Direct(symbol, name)`, and a
`Static(ty, decl)` callee too. `name` is the written name `<type>.<method>` of `decl`.
`symbol` is `method_symbol` of the type of the receiver (the type row of `recv` with no
`peek` or `poke`, or `ty`), the method and `ResolvedCall.unit`, so two units' private
methods of one name are two symbols (C5). The receiver of a `Method` is the FIRST operand of the
call, with the convention `receiver` of the callee row, and the arguments come after it with
the conventions of their rows. A `Static` has no receiver. The printer writes the call as
`call @Counter.bump(copy _1 @inout, const 4_i32 @guaranteed)`. The emitter calls the
function that the declaration round declared for the symbol (`emit_extension_method_decl`):
the receiver of a `peek self` and a `poke self` method crosses by address, and every other
receiver by value, as the convention says.

An `Indirect(value)` callee of SHIR, a call of a function value, lowers to
`Indirect(Operand)`. The operand is the closure value: a `Copy` of its place, or a temporary
of the statement. The convention of each argument comes from the parameter modes of its
`FunctionType`, because the modes are part of the type: `typecheck` reads them through
`semantics/param_modes.py` (`CalleeKind.INDIRECT`) and writes the convention row of each
argument, as for a free call (7.3). The emitter loads `fn_ptr` and `env_ptr` from the value,
and passes the environment first, then each argument by its convention. SLIR does not see
the layout: the emitter reads the semantic type of the operand (8.7). The verifier checks
each `Convention` against the `FunctionType` of the operand (8.13). A named function as a
value is `Aggregate(AggClosure(ty), [FnRef(symbol)])`, with no environment (8.7), and
`materialize_function_ref` (`backend/runtime/closures.py`) becomes the emitter of that
case. A generic function as a value names the instance that its position gives (7.3). The
`Indirect` call of an `IteratorValue` walk has an iterator value as its operand (8.9).

**A library callee.** A library needs nothing, because its units are ordinary units of the
build: a function, a method or a static of a library has a declaring unit, and its callee
row is the row of any other unit.

### 8.7 Rvalues

```
Rvalue = Use(Operand)
       | Binary(op: BinOp, Operand, Operand, user: bool)   # never `and`/`or` -- see 8.9
       | Unary(op: UnOp, Operand, user: bool)
       | Cast(Operand, target: Type)
       | Aggregate(kind: AggKind, parts: [Operand])   # struct, tuple, enum variant, array,
                                                      # closure, iterator
       | Discriminant(Place)                     # an enum's tag, as i32
       | Clone(Operand)                          # the ONE deep copy, still one seam
       | Len(Place)
       | Slice(Place, start: Operand, end: Operand)   # a borrowed `T[]` view
       | CharRange(Place, start: Operand, end: Operand?)  # the byte range of characters
       | CharDecode(Place, start: Operand, end: Operand)  # the `char` at a byte range
       | Ref(Place, mode: BorrowMode)            # peek / poke
```

`Discriminant` exists because `SwitchInt` needs an integer, and a `match` or a `??` switches
on a tag.

**The user mark.** `user` on a `Binary` or a `Unary` is true when the user wrote the
operator. Only the lowering of a SHIR `Binary` or `Unary` sets it. The compiler's own
arithmetic has no mark: the counter of a counted loop (`+ 1`), the count of a range
(`end - start`, and `+ 1` for `..=`), the item of a range (`first + k`, `first - k`), the
inclusive end of a slice (`+ 1`), the bounds checks and the range tests of a `match`. The
printer writes the mark before the operator text (`_3 = user copy _1 + copy _2`), and the
verifier accepts both forms. The overflow mode (ADR 0002) checks only the marked
arithmetic, because the compiler's arithmetic can need a value that the type of the user
does not hold (the count of `i32.MIN..i32.MAX`). The backend reads the mark: in `trap`
mode a marked integer `+`, `-`, `*` or negation goes through the `with.overflow`
intrinsic of its sign and stops with RE2032, which names the operator and the type at
compile time; in `wrap` mode a marked signed `/` or `%` gives `0 - left` or 0 for a
divisor of -1. The check is not a SLIR `Trap`, so the SLIR of a body is the same in each
mode, except the RE2031 check of `/` and `%`, which lowering leaves out in `wrap` mode.

**A shift count.** A shift count at or above the width of the value, or a negative count,
follows the overflow mode too (`_emit_shift`, `backend/expressions/operators.py`). In `trap`
mode a marked shift stops with RE2034. In `wrap` mode, and for a shift that the compiler
made, the count is masked to the width (`value << (count & (width - 1))`), as Rust does. The
mask also keeps LLVM from an out-of-range shift, whose result is poison. The range is read
from the count as the user wrote it, before it is brought to the width of the value, because
a `u64` count of 256 narrowed to a `u8` is 0. A count that the compiler can read never gets
here out of range: that is CE2512. A width is a power of two, so the count is in range when
its bits above the low `log2(width)` are 0, and a negative count has the sign bit set. The
check is a `switch` on those bits, not a compare and a branch, because LLVM's SimplifyCFG
does not converge on a nest of thousands of compare-and-branch checks (the fixtures under
`tests/operators/deep_nest_operand_reads/`). Every check of a function goes to ONE fail block
(`RuntimeErrors.exit_block_with_i64`), whose phi takes the count of each site, and that block
calls ONE cold function for each text. The operator and the type are in the text at compile
time, so the count is the only run-time value. A fail block for each site makes LLVM merge
thousands of identical calls, and that is slow. A SLIR `Const` count gets no check, because
CE2512 has already read it (`backend/slir/values.py`).

**An array value.** The kind of an array is `AggArray(ty, runs)`. `ty` is the `T[N]` or the
`T[]` of the value, and `runs` holds one run for each run of the `ArrayInit`, in order:

```
ArrayRun = RunOne                 # one part: the value of one slot
         | RunRepeat              # two parts: the value, then the count
         | RunSequence(step: int) # two parts: the first value, then the count;
                                  # slot k holds first + step * k (an `i32` element)
```

The parts of the `Aggregate` are the parts of each run, in the order of the runs. A count is
an `i32`. A count below zero fills no slot: the emitter reads it as zero. Each count of a
`T[N]` is a constant, and the counts add up to `N`. A `T[]` with no run is the empty array,
`{0, 0, null}`. A plain element copies, so the emitter fills the slots with stores, a walk
or one `memset`, and a `T[N]` of constant parts with one store of its constant. The emitter
builds a `T[N]` in the place of its `Assign`. A `T[N]` of more than 64 bytes is never one
first-class LLVM value (LLVM is slow on a large aggregate load or store): it is never one
constant, a `Use` of it is one `memcpy` from the address of its place, and a part of that
element type is the address of its value, which each slot takes with one `memcpy`. Such a
part is read while the slots fill, and a reference can make any place an alias of the place
of the `Assign`. So when a part moves by address, the emitter builds the array in a fresh
slot and then copies it with one `memcpy`. A part that does not move by address is a value
that the emitter reads before the first slot changes, so that array is built in the
place. A call argument, a parameter and a return value of such a `T[N]` cross by address
(`call_signature`, `backend/functions/signature.py`): a value parameter is a pointer, and the
callee copies it into its own slot at its entry; the answer goes into a slot that the caller
gives as the last LLVM parameter, the function answers `void`, and `return` copies `_0` into
that slot. A deep copy of such a `T[N]` goes from the address of its source into the slot of
its destination (`copy_out_into`, `backend/ownership.py`). An `unsafe external` and `main`
keep their signatures. Over an owning element,
the part of a `RunOne` is a `Move` or a constant: the slot takes the value.
The value part of a `RunRepeat` is a `Copy` or a constant, never a `Move`: the run BORROWS
its value, and the emitter writes a deep copy of it into each slot, over `copy_out` (the
seam of the `Clone` arm). A value that is a new value is a temporary of the statement, which
drops it at the end of the statement.

`Len(place)` is the length of a `T[N]`, a `T[]`, a `List@(T)` or a `string`, as an `i64`
(ADR 0001). It is the length that a bounds check and a walk read; the counter of a walk is
an `i64` too. The method `len()` is a call and not a `Len`: it answers the stored `i64`.
`Slice(place, start, end)` reads a `T[N]` or a `T[]`: two `i64` operands, and `end` is
exclusive. Its value is a `T[]` descriptor that views the storage of `place`. On a `string`,
the two bounds are BYTE offsets, and the value is a `string` view that keeps the ASCII bit.

`CharRange(place, start, end)` reads a `string` and two `i64` character indexes. Its value
is an `i64[3]` (`CHAR_RANGE`): the byte offset of the character `start`, the byte offset of
the character `end`, and 1 when `0 <= start <= end <= count` holds, else 0. The two offsets
are valid only when the check holds. It is ONE rvalue, so a string slice reads the text ONE
time: with the ASCII bit, the offsets are the indexes and no scan runs; else one forward
scan (`llvm_utf8_char_range`) stops at the character `end`. The open slice `s[a..]` gives a
`CharRange` with no `end`: the end offset is the size, with no scan, and the check is
`0 <= start <= count`. The emitter is `emit_char_range` (`backend/string_chars.py`).
`CharDecode(place, start, end)` reads a `string` and the two `i64` byte offsets of a
`CharRange`, and its value is the `char` whose UTF-8 bytes they bound, an `i32`. It reads
no byte at or past `end`. The emitter is `emit_char_decode` (`backend/string_chars.py`). **A VIEW** is
a local that a `Slice` writes, or a view local that a `Copy` writes (8.2): it owns nothing,
so drop placement gives it no drop, nothing moves it, no other statement writes it, and no
statement copies it into an owning local (8.13).

**`Clone(operand)`** is the ONE deep copy. Every copy of an owning value that
a read receiver answers is a `Clone`, and `x.clone()` of every type lowers to
`Clone(copy x)`. Its operand comes from the shape of the receiver: a receiver that is a
place gives `Clone(copy <projection>)`, a copy of the projection of the place. A receiver
that is a temporary gives no `Clone`: the value is a `Move` of the projection of the
temporary, because the temporary is spent whole (an enum payload has no sibling): the move
of the projection moves the temporary on that path (8.10, rule 3), so it gets no drop
there. The emitter has one arm for `Clone`, over `copy_out` (8.2).

`Ref(place, mode)` writes an address local (8.2), and nothing else: the address of `place`
with the mode `peek` or `poke`. It is the one write of that local.

A closure and an iterator have one layout, four words. `AggKind` keeps them apart, because
the backend reads the SEMANTIC type and never the layout to know which one it has
(`iteration.md`, ruling 10).

**A closure value.** The kind of a closure is `AggClosure(ty, env)`, `ty` is the function
type of the value. The first part is the constant `FnRef` of the lifted function (8.5), and
one part follows for each capture, in slot order (8.9). The emitter allocates ONE heap block
for the environment, with a checked `malloc`, stores each part after the first into it in
slot order, and fills the four words `{fn_ptr, env_ptr, drop_ptr, clone_ptr}`. `drop_fn`
and `clone_fn` are the lifecycle pair of the environment struct type (`backend/lifecycle.py`,
the seam "Clone/destroy pair per type kind"): one `linkonce_odr` pair for each layout. SLIR
writes no glue. A closure with no capture has a null `env_ptr` and glue that does nothing.
The destroy of a closure value is an ordinary `Drop(place)`, which reaches that pair through
the one destroy seam. The lifted function reads a capture through the place
`Field(_1, k)` (8.9). `env` is the struct type of the environment, with one field for each
capture, and its name comes from its layout (`__closure_env<i32, string>`). A named function
has no `env`, and takes its thunk: it has no environment in its own signature.

**An iterator value.** The kind of an iterator producer or a lazy adapter is
`AggIterator(ty, source, heap)`. `ty` is the `Iterator@(T)` of the value. `source` names one
row of a CLOSED table of the producers and the adapters: `IterElements(container, lent)` for a
contiguous cursor, `IterMapView(container, view, lent)` for each view of a `HashMap`,
`IterText(method, lent, delimiter)` for a cursor over the text of a string, `IterRange(step)`, `IterNew(value, next)`, and one row for each lazy adapter:
`IterMap(source, function)`, `IterFilter(source, function)`, `IterEnumerate(source)`,
`IterZip(source, other)`, `IterCloneEach(source)`, `IterTake(source)`, `IterSkip(source)`,
`IterStepBy(source)`, `IterChain(source)`, `IterTakeWhile(source, function)` and
`IterFlatMap(source, function)`. In an
adapter row, `source` is the `Iterator@(T)` type of the inner iterator, `function` is the
function type of the argument, and `other` is the iterator type of the right side of `zip`;
the second iterator of `chain` has the type `source`. Its parts are the operands that the
row reads: the container (a read of its place when `lent`, else its move), the first value
and the count of a range, the value of `Iterator.new`, and for an adapter the move of the
inner iterator, then the move of the function value or of the second iterator, or the count
as an `i64` (`take`, `skip`, `step_by`). `heap` is the
answer of `OwnershipResults` (7.9), and the kind carries it, so the
emitter decides nothing: a LENT iterator that no `peek` return takes out of the function has
its state on the stack (`heap: false`), and an OWNED iterator, or a LENT iterator that
leaves through a `peek` return, has its state in a heap block (`heap: true`). The emitter of
the row builds the state and supplies `next_fn`, `drop_fn` and `clone_fn`. The producers of
`backend/runtime/iterators.py` (`iterator_value`, `emit_lent_cursor`, `emit_owned_cursor`, `emit_next`) and
the adapters of `backend/runtime/iterator_adapters.py` are that table, over operands (9.7):
SLIR writes no glue. The `peek` return of a lent iterator (4.4, `borrow-model.md` S10h)
moves the WHOLE chain to the heap: each adapter of the chain reads the same `heap` answer.
The drop of an iterator value is a `Drop(place)` that calls its `drop_fn` (8.10, rule 7).
A CONSUMER (`fold`, `partition`, `collect`) is no aggregate: it is one `Call` of
`Builtin(iterator <name>)`, with the iterator `Owned` first and each argument `Owned`, into
a local of the type of its answer. The emitter row of the `iterator` family walks the
iterator to its end in the function of the caller and destroys it. SLIR writes no walk for
it, so the walk of a consumer and the `next_fn` bodies of the adapters stay in one seam
(`backend/runtime/iterator_adapters.py`). The answer of a `peek` return whose type holds an
iterator is an owned value, and it has no view local: it borrows its sources, and it owns
its state (`answers_an_iterator`).

### 8.8 Terminators

Six, because a call is not one of them (8.1):

```
Goto(BlockId)
SwitchInt(Operand, targets: [(int, BlockId)], otherwise: BlockId | None)
Choice(targets: [BlockId])         # a check-only function only (8.2). No condition
Return
Trap(code: str, args: [Operand])   # run-time traps. Exits. Never unwinds
Unreachable
```

`otherwise` is `None` when no other value can reach the switch, as for the tag of a
`Result`. The printer writes it as `otherwise: unreachable`.

`Choice` jumps to one of its targets with no condition, and the analysis follows each. The
`expand` of a template body lowers to a header that ends in a `Choice` of the body and the
exit, because the body runs zero or more times. The verifier refuses a `Choice` in a
function that is not check-only, and the emitter refuses it with an internal error.

`Trap` carries operands because the registry text is a printf format string and some traps
print values: [RE2020](../error-catalog.md#re2020) prints the index and the size. Each printf
conversion of the text takes one operand, in order, and the conversion gives the type of
that operand: `%d` takes an `i32`, and `%.*s` takes a `string`. The trap reads each operand
as a `Guaranteed` argument, so an operand is a `Copy` or a `Const` and never a `Move`, and
it drops nothing, because the program ends there. The trap
emitter prints a `string` operand with `%.*s` from its fields, the size and the data,
because a Sushi string has no NUL at its end. A text holds no conversion of another kind.

The trap of an `assert` is [RE2026](../error-catalog.md#re2026), and its text
is `assertion failed at %.*s%.*s`. The first operand is the position of the `assert`, a
`Str` constant: the file of the body as a diagnostic names it (`display_filename`, which
SLIR lowering reads one time for each body), the line and the column (`file:line:col`). The
second operand is the message. With a message, the position ends in `: `, and the operand of
the message is the value of the message expression. With no message, the second operand is
the empty string, and the position has no `: `. So the two forms print `assertion failed at f.sushi:3:5: the message`, and `assertion failed at
f.sushi:3:5` for a bare `assert`. A value that the compiler knows, such as the position, is
a constant operand: the text of RE2026 holds no `{name}` slot, because the backend would put
the file name in a printf format string.

The trap of `expect` is [RE2029](../error-catalog.md#re2029), and its text is
`expect failed at %.*s: %.*s`. The first operand is the position of the call, a `Str`
constant (`file:line:col`, with the file named as for an `assert`). The second operand is the
message, which the failing block evaluates (7.4). The full line is
`Runtime Error RE2029: expect failed at <file:line:col>: <msg>`, and the exit code is 1. The
trap prints its code and the position, as the trap of an `assert` does.

The trap after the last arm of a `match` is [RE2023](../error-catalog.md#re2023), and its
text is `no match arm matched the value (expected %.*s)`. Its one operand is the source text
of that arm, a `Str` constant, as a diagnostic quotes it (7.8). The typecheck pass refuses a
match that misses a value (CE2040, CE2074), so no program reaches this trap: it is the
backstop of the checker.

### 8.9 SHIR to SLIR, construct by construct

| SHIR | SLIR |
|---|---|
| `If(c, t, e)` | `SwitchInt(c, [(0, else_bb)], otherwise: then_bb)`; with no `else`, the zero edge goes to the join, or to a block of its own that goes to the join when the condition has a local (see below). The blocks are made in the order `then`, `else` or the zero block, join; with no `else` and no condition local, the join is the zero target. With an `else`, the join is made after the two arms, and no join is made when no block reaches it |
| `Binary(and/or)` | **two blocks.** Short-circuit is control flow, never an rvalue. The left operand goes into the place that takes the value; a `SwitchInt` on it goes to the join (`and` on a zero, `or` on any other value) or to the right block, which writes the same place and goes to the join. The temporaries of the right operand die in its block |
| `Try(e)` | evaluate `e` into a temporary; `Discriminant` into a local; `SwitchInt` with `otherwise: None`; the `Ok` block moves the payload (`Downcast` + `Field`) into the place that takes the value; the `Err` block builds the `Err` into `_0`, runs the drops of every scope that it leaves and returns. A `Try` across two error types (a `Conversion` row) calls the conversion in the `Err` block first: the error moves into the call, `Direct(<conversion symbol>, "<source>.as")` with one `Owned` operand, the answer goes into a temporary of a scope of the `Err` block alone, and the `Err` of the channel takes it |
| `Cast(e)` | a numeric cast and a cast to the type of `e` are the `Cast` rvalue; a cast with a `Conversion` row is the call `Direct(<conversion symbol>, "<source>.as")` of the body of the conversion, with `e` as its one `Owned` operand. The body of a conversion is a function with `_1` owned (`nom self`), and its symbol is `extension_decl_symbol`: the symbol of `as` on the source with the target after it, with no unit |
| `Try(e)` that reads through a borrowed owning wrapper (a `REJECT` row, 7.9) | `e` is a place, and nothing takes it: `Discriminant` of the place into a local and `SwitchInt` as above. The `Ok` block writes a view local (8.2) with a `Copy` of `Field(Downcast(place, Ok), 0)`. The `Err` block copies the error into the `Err` of `_0` with `Copy`, runs the drops of every scope that it leaves and returns: `borrow` refuses an owning error there (CE2411, `tests/borrow/try_on_a_borrowed_owning_result/`), so the error is plain |
| a let-borrow (an `Assign` with `is_init` and a `REJECT` row, 7.9) | a view local (8.2), written with a `Copy` of the place |
| the rebind of a let-borrow to a view of a part of its owners (an `Assign` with no `is_init` and a `REJECT` row, 7.9) | the view local of the `let`, written again with a `Copy` of the new view; no drop and no new region (`rebind_view`) |
| `Try(Call(or_err, [e]))` over a borrowed `Maybe` (a `REJECT` row on the receiver, 7.9) | ONE named shape, with no call and no `Result` value: `Discriminant` of the `Maybe` place into a local and `SwitchInt` on it. The `Some` block writes a view local (8.2) with a `Copy` of the payload projection `Field(Downcast(place, Some), 0)`. The `None` block builds `Err(e)` into `_0` with the `Move` of `e`, runs the drops of every scope that it leaves and returns. The `Maybe` place is read first (`taken_wrapper`: a get-out receiver goes into a view temporary), then `e`, before the switch; a named `e` and a field take go into a temporary of the statement, so the `None` path moves the temporary and the `Some` path drops it at the top of its block. When the `Maybe` is a get-out of a temporary container, the `let` of the payload keeps the container in a hidden owner local of the block: the walk to it crosses each `??`, each get-out and each read-through `or_err`. Over an owned receiver, `or_err` is an ordinary `Builtin` call with an `Owned` receiver, and `??` is the ordinary `Try` (8.3) |
| a reference `let` (an `Assign` with `is_init` whose value is a `Borrow`, 7.5) | an address local (8.2): `_5 = ref poke <place>` (or `ref peek`), after a `BeginBorrow` of the root of the place with the same mode, to its last use (the liveness on SLIR, 7.9). A constant that is an aggregate gives the `Static` of its value, and the `Ref` reads that place (8.4). Any other constant is first copied into a hidden local of the block that drops nothing, and the `Ref` reads that local. The slot of a map (`m.get_or_insert(k, v)`) is a call of the `address_of` row (8.6) into a hidden local of the block, then the `Ref` of its `Deref`, in a region over the root of the map and one over the address local |
| a `peek` or `poke` binder of a pattern, `Own(poke x)` included | an address local of the scope of the arm, written with the `Ref` of its payload place (for a variant, `Field(Downcast(place, variant), index)`; for the pointee of an `Own(...)`, `Deref(Field(place, 0))`), in a region over the root of that place, with the mode of the `Ref`, to its last use (the liveness on SLIR, 7.9) |
| `Return` in a function with a `peek` return | `_0 = copy <place>`: the value goes to the caller as it is (`borrow-model.md` S10h): it crosses by value, as a plain borrow does (the 16-byte descriptor of a `string` or the 24-byte descriptor of a `T[]`), and not as an address. The callee never drops `_0` |
| a call of a function or a method with a `peek` return | the destination of the `Call` is a view local (8.2), in a region over the owner of each source argument (7.3, 7.9): a `let` reads the owners of its `Loan` rows, and a temporary the root (or the owners, when the root is a view local) of the operand of each source argument. A source that is a constant has no owner, so a `let` of the answer of a call whose sources are literals has no `BeginBorrow`. One rule serves this answer and the view answer of a container call: the owner set has two sources. A `peek` return of a plain type answers an ordinary local |
| a call of a method of `answers_view` (`get`, `first`, `last` of a `List`; `get` of a `HashMap` or an `Own`) | a `Call` of `Builtin(BuiltinMethod)`; its destination is a view local (8.2) in a region over the owner of the receiver (7.9). When the element is plain, the destination is an ordinary local, and the answer is a plain copy |
| `Match` on an enum | when each arm is `_`, or a variant (or an `Or` of variants) whose items are binders or `_`: ONE `Discriminant` of the scrutinee into a local and ONE `SwitchInt` on it. Each variant of an arm is one case of that arm, at its tag, and `otherwise` is the `_` arm, or `None` when the arms cover the enum. Else a chain of tests in source order (see below). A binder reads its payload value through `Downcast` + `Field`. A `peek` or a `poke` binder over a get-out of a slot (`match m.get(k):`) reads each payload through one more step, the `Deref` of that `Field`, because the scrutinee is then the answer of the `address_of` row (see below). An `Own(...)` item tests nothing: its pointee is at `Deref(Field(place, 0))`, and a test or a binder inside it reads that place |
| `Match` on an integer | with only literal arms: ONE `SwitchInt` on the value. Each literal alternative of an arm is one case of that arm, at the value that the type of the scrutinee reads (`semantics/integer_patterns.py`: lowering calls `literal_value` and `pattern_interval` over the written constant and the scrutinee type, and reads no row), and `otherwise` is the `_` arm, or `None` when the arms cover the type. With a range arm: a chain of tests in source order (see below). A literal is a `SwitchInt` on the value with one case; a range is two compares, `>=` its low bound and `<=` its high bound, each into a `bool` local and a `SwitchInt` on it |
| `Match` on a string | a chain of tests in source order (see below): each a `Call` of the intrinsic `eq` (8.6) into a `bool` local, and a `SwitchInt` on it |
| `Match` on a tuple | always a chain of tests in source order (see below). The parts of a tuple pattern are at the places `Field(place, index)` of the scrutinee, and each part is tested by the rule of its own kind: a literal, a range, a variant, a nested tuple; a binder and `_` test nothing. A place that owns is read where it is, and a new value is a temporary of the match statement, which drops it at its end. A tuple LITERAL builds no tuple, at each depth (ruling 3 of `tuples.md`, `in_place_parts`), so a `poke` binder writes the place of its leaf: each leaf is evaluated once, from left to right, as a scrutinee of its own (a place is read where it is, a new value and a leaf that the match takes go into a temporary of the statement, and so does a place of a plain value when a later leaf can call, `settled`, but not a leaf that a `poke` binder writes, `written_leaves`), and the parts of a tuple pattern are at the operand of each leaf, in the shape of the literal. A binder of a whole nested literal is CE2445 of the typecheck pass, so no nested literal is ever built here |
| `Loop`, kind `While` | header block, `SwitchInt`, body, `Goto` header. The blocks are made in the order header, the blocks of the condition (an `and` or an `or` in it), body, the zero block (when the condition has a local, see below), exit |
| `Break`, `Continue` | the drops of each scope of the loop body that it leaves (8.10, rule 2), then `Goto` the exit, or for a `Continue` the next round: the header of a `While`, the step of a `CountedRange` |
| `Loop`, kind `CountedRange` | in the scope of the loop statement: each bound one time, the start first, into an `i32` local (a constant stays a constant), the count `end - start` into a local (plus one when inclusive), and a counter local at 0. The header compares `counter < count` into a `bool` local and switches; a count below one walks nothing, so the count needs no clamp. The body writes the binder first: `start + counter`, or with `.rev()` `last - counter`, where `last` is `end` (less one, into a local, when exclusive). The step block adds one to the counter and goes to the header; the end of the body and a `Continue` go to the step. Two constant bounds take the count and the first value of `plan_range` (`semantics/ranges.py`) as constants. The zero edge goes to a block of its own as for a `While`. The blocks are made in the order header, body, step, the zero block, exit |
| `Loop`, kind `Cursor` | `Len` into a local, then the `CountedRange` shape. When the root of the container is a view local that a `let` or a binder names, the container of the walk is a copy of the view: `Copy` of its place into a hidden view local of the loop statement, in a region over the owners of the view (`lower_iterators._container`). The `Len` and each index read the copy, so a rebind of the view in the body does not reach the walk (#1689), and a change of an owner is CE2412 |
| `Loop`, kind `HashMapCursor` | the `Protocol` shape with a built-in step: a hidden cursor local (an `i64` slot index, `0` at the entry), and each round a `Call` of `Builtin(hashmap cursor_next)` (8.6, the row of the view) with the map `InGuaranteed` and the cursor `Inout`, into a view local of the type `Maybe@(item)`, or `Maybe@(item*)` for a `peek` or a `poke` binder; then `Discriminant` and `SwitchInt`. The `Some` block writes the item into a view local (8.2), in a region over the map (7.9), so a change of the map in the body is CE2412, as for a `Cursor`. A `peek` or a `poke` binder is an address local, with one `BeginBorrow` over the map and one over the `Maybe` local, because the rule of an address local (8.13) reads the root of the place of its `Ref`. The walk has the block shape of the other walks, and it has no bucket layout and no second CFG. A map that is a view is copied at the entry, as for a `Cursor`, and each step reads the copy |
| `Loop`, kind `Protocol` | the iterator in a hidden owning local (or an `Inout` place, for a walk in place); each round calls `next()`, `Discriminant`, `SwitchInt` |
| `Loop`, kind `IteratorValue` | the same shape: each round an `Indirect` call whose operand is the iterator value. The emitter reads the semantic type of the operand, an `Iterator@(T)`, and calls its `next_fn` with its state (`emit_next`). An item that the walk owns moves into the binder, and the `None` edge drops the `Maybe`. A lent item is a view of the `Maybe`. A tuple item whose parts differ in mode is a view too, and each owning part that the walk owns moves into a hidden owner local of the round, which drops at each exit of the round (`semantics/slir/lower_iterators.py`) |
| an iterator producer or a lazy adapter | ONE `Aggregate(AggIterator(ty, source, heap))` (8.7) into a fresh owning local: `source` is the row of the producer or the adapter, and `heap` is the heap decision of `OwnershipResults` for the `shir_id` of the call. The emitter of the row builds the state and supplies the three functions (`backend/slir/iterators.py`) |
| `Range` as a value | an owned iterator: an `AggIterator` of the range row, with its first value and its count as parts and `heap: true`. The formula of the range is `semantics/ranges.py`, and lowering writes the count, so the backend has no twin of it |
| a consumer (`fold`, `partition`, `collect`) | ONE `Call(Builtin(iterator <name>))` with the iterator `Owned` first and each argument `Owned`, into a fresh local of its answer (8.7). The emitter walks the iterator to its end and destroys it |
| `Interp(parts)` | ONE `Builtin(Intrinsic("interp"), types)` call into a fresh owning local, with one `Guaranteed` operand for each part in order (an empty text part gives none). The backend expands it with the string-builder emitters (9.7), so the builder state stays out of SLIR |
| `Lambda` | one `SlirFunction` cut from the body (9.8), with the symbol of `LiftResults`: its environment is `_1`, with the convention `InGuaranteed`, and its declared parameters come after it. A capture is the place `Field(_1, k)`, where `k` is the slot of the capture. Then ONE `Aggregate(AggClosure(ty))` (8.7) into a fresh owning local: the first part is the constant `FnRef` of the symbol, and one part follows for each capture of `LiftResults`, in slot order, a `Copy` or a `Move` of the captured local by the `Ownership` row of the capture (7.9). A lambda with no capture has the `FnRef` alone. An expression body with a channel returns its value in `Result.Ok`, and a bare `~` body evaluates a value that it does not return (`semantics/slir/lower_closures.py`) |
| `ArrayInit(runs)` | each value in the written order, as for a `StructInit` (a place that a later call can change goes into a temporary first), then ONE `Aggregate(AggArray)` with its runs (8.7): a run-time count is a part; a range with two constant bounds takes the count and the first value of `plan_range`. The emitter fills the slots: unrolled stores, a constant walk, a run-time walk, one `memset` for a repeated constant byte, and one constant for a `T[N]` of constant parts of at most 64 bytes. A count below zero fills nothing (`semantics/slir/lower_arrays.py`, `backend/types/arrays/runs.py`). Over an owning element, a `Single` value is a `Move` or a constant, and a repeated value is a `Copy`: a place of an owning value stays where it is (a temporary would drop a copy that it does not own), and a new value is a temporary of the statement, which drops it at its end. The emitter writes a copy of the repeated value into each slot over `copy_out` |
| `Index` read | the index into a local of the statement, `Len` (or the constant `N` of a `T[N]`), the `u32` casts of the index and of the length, `<`, `SwitchInt`, `Trap("RE2020", [index, length])` on the failing edge; then the place `Index`. No check when `unchecked`, nor for a constant index of a `T[N]` that is in range. A base that is a constant with an aggregate value is a `Static` (8.4): the element is a `Copy` of the projection of the `Static`, and nothing is copied. An owning element in a `let` is a view local (8.2) in a region over the array; in a borrowed position (a `Guaranteed` argument, a part of an interpolation) it is a `Copy` of the place |
| the concat peephole: a rebind `s := s.concat(x)` of a local whose old value the function holds, where the receiver of `concat` is the local itself | `Call(Builtin(string.concat_in_place), [(copy s @inout), (x @guaranteed)])` into a `~` temporary, and NO `Drop` of the old value: the emitter grows the buffer of `s` in place when `s` owns it, and copies it when `s` does not (`string_append`). The argument is evaluated first, and the call reads `s` after it, so an argument that changes `s` is refused ([CE2412](../error-catalog.md#ce2412)), and one that moves it too ([CE2401](../error-catalog.md#ce2401), #1408). The local must hold a value of its own on the straight line: a live local, an `Inout` parameter or a `poke` address local. A local whose state is unknown or moved (a `Guaranteed` parameter before its first rebind) takes the general path (rule 6 of 8.10), and so does a local over which a borrow region is open at the rebind, a rebind whose argument is a view of the local (`s.trim()`, `s.sleft(n)`, `s[0..4]`, `s.split_once(":")??.1`, the answer of a call with a `peek` return over `s`: the view opens a region over the local for the statement), and a field or an element target (`semantics/slir/lower_rebind.py`) |
| `Index` write (`arr[i] := v`) | the value first (a value that is no constant goes into a temporary), then the index and the same bounds check, then the store into the place `Index`. Over an owning element, rule 6 of 8.10: then `Drop(Index(place, i))` of the old element before the store, which moves the temporary (`part_write`, the drop from `drops.py`) |
| `Slice` | the bounds into locals of the statement (an inclusive end plus one), `end <= len` and `start <= end` as `u32` compares, `&`, `SwitchInt`, `Trap("RE2028", [start, end, length])` on the failing edge, then the `Slice` into a view local; never unchecked. A check that the constant bounds prove is left out. An open slice `a[i..]` has the length as its end and one compare, `start <= len`, and its trap is `Trap("RE2028", [start, length, length])`. A fixed array in a temporary of the statement is copied after the bounds into a hidden view local of the block (of the block of the view, for a rebind), and the `Slice` reads that copy, because the view can live after the statement (`kept_for_a_view`, #1685). The same is true for an operand that goes by address to a call with a `peek` return. An owning base goes into a region before a bound that can call, so a change of it by the bound is CE2412: a base with a descriptor through a view local (`settled`), and a fixed array that is a place through an address local of the statement (`addressed`), because a copy of it would hold the elements in the frame (#1690). An address local is never over a place that is inline in a temporary of the statement (`ends_with_the_statement`): the slice, or the call with a later argument that can call (`held_receiver`), reads the temporary where it is, and `kept_for_a_view` copies it after the bounds or the arguments. So the place behind an address local outlives the statement, and `kept_for_a_view` copies nothing behind it |
| `Slice` of a `string`, and `Index` of a `string` | the bounds into locals of the statement (an inclusive end plus one; `s[i]` is `i..i+1`), then ONE `CharRange` into a local of the statement, `SwitchInt` on its third value, and on the failing edge `Len(base, chars)` into a local and `Trap("RE2028", [start, end, length])` (a slice) or `Trap("RE2020", [index, length])` (an index). An open slice `s[a..]` has a `CharRange` with no end, and its trap is `Trap("RE2028", [start, length, length])`. The count of characters for the message is made only on that edge. Then the `Slice` of the two byte offsets into a view local (a slice), or the `CharDecode` of the two byte offsets into a `char` local (an index). An `unchecked` index has no switch. `s.get(i)` is the `CharRange` of an index with no trap: its `SwitchInt` goes to a `None` on the failing edge and to `Some` of the `CharDecode` on the other (`semantics/slir/lower_arrays.py`) |
| an integer `/` or `%` | the two operands, then `SwitchInt(divisor, [(0, zero_bb)], otherwise: next_bb)`; `zero_bb` ends in `Trap("RE2030", [])`. On a signed type the switch also has `(-1, minus_bb)`, and `minus_bb` is `SwitchInt(dividend, [(MIN, overflow_bb)], otherwise: next_bb)`; `overflow_bb` ends in `Trap("RE2031", [])`. The `-1` case is in `trap` mode alone: in `wrap` mode the backend gives the answer. Then the `Binary` in `next_bb`. The switches read the operands, so the check makes no local. A constant operand that proves a case false leaves out that case, and a switch with no case left is not emitted: a divisor of `-1` goes directly to the switch on the dividend |
| a method of an array | a `Call` of `Builtin(BuiltinMethod)`: the receiver first (a `Copy` of its place, a constant, or a temporary of the statement), then each argument with the convention of its row (8.3). The emitter gives the family the address of the receiver (8.6), and one emitter of the family serves a `T[N]` and a `T[]` (`backend/types/arrays/dispatcher.py`) |
| `Assert` | `SwitchInt(c, [(0, fail_bb)], otherwise: next_bb)`. The failing block evaluates the message in a scope of its own and ends in `Trap("RE2026", [position, message])` (8.8); its temporaries get no drop. The next block goes on with the state of the locals before the failing block. The blocks are made in the order fail, next. A condition local ends at the top of the two blocks, as for an `If` |
| `expect(msg)` on a `Result` or a `Maybe` | the receiver into a place (a constant into a temporary), `Discriminant` into a local, and `SwitchInt(tag, [(success tag, next_bb)], otherwise: fail_bb)`. The failing block evaluates the message in a scope of its own and ends in `Trap("RE2029", [position, message])` (8.8); its temporaries get no drop. The next block goes on with the state before the failing block, and reads the payload through `Downcast` + `Field`: a `Copy` of a plain payload. An owning payload of a receiver that is a place is a `Clone(copy <projection>)`, because the receiver is a read (8.3); of a receiver that is a temporary it is a `Move` of the projection, which moves the temporary (8.7). A new value as the receiver is a temporary of its statement, which drops it where it is not moved. The blocks are made in the order fail, next |
| `realise(default)` on a `Result` or a `Maybe`, and `err()` on a `Result` | lowered as `expect` is: the receiver into a place, `Discriminant` into a local and `SwitchInt` on the tag; no call. `realise` writes the payload on the success path (`Downcast` + `Field`) and the default on the other path; `err` writes `Some` of the error on the `Err` path and `None` on the other path. A plain value is a `Copy`. An owning value of a receiver that is a place is a `Clone(copy <projection>)`, and of a receiver that is a temporary a `Move` of the projection, which moves the temporary on that path (8.7). The default of `realise` is a `Move` of its temporary, or a `Clone` of a place. Each copy stands on its own path, because on the other path the payload field holds the bytes of the other variant. A temporary that one path takes (the receiver on the success path of `realise` and on the `Err` path of `err`, the default on the other path of `realise`) drops on the other path, and a temporary receiver that owns drops at the read on each path that moves nothing out of it, as the receiver of a `nom self` method does, so the paths meet with it moved (8.10, rule 3). This point is visible for an error type or a payload type with a user `Drop`. Each path writes one temporary of the statement, which is the value of the call. A copy of an error goes into a temporary of its path, which the `Some` takes |
| `x.clone()`, of any type | the rvalue `Clone(copy x)` (8.7) of a place, of a constant and of a view (a get-out goes into a view local first); no call. A receiver that is a temporary is the copy itself: `make().clone()` is the value of `make()`, and a chain `a.clone().clone()` makes one `Clone` (`semantics/slir/lower_copies.py`) |
| `StructInit`, `TupleInit` | each field (each part) in the WRITTEN order (7.4), then ONE `Aggregate(AggStruct)` (`Aggregate(AggTuple)`) of the instance type, with the parts in the declaration order. A new value goes into a temporary of the statement in that order. A place, or a constant, is read at the `Aggregate`. A place is copied into a temporary first when a later field in the written order can call a function, because the call can change the place through a `poke`; a literal, a name of a constant, a place, an operator and a construction over such values call none. A literal and a name of a constant never change, so they get no temporary. A part that owns is a `Move`: of a local by the `move` row of `borrow`, or of the temporary of a new value; a constant stays a constant. A place of an owning part is never copied into a temporary. The operands of a binary operator, of a call (a receiver by value, then each argument by value), of an enum construction and of an interpolation take the same rule: a place of a plain value goes into a temporary first when a later operand can call (`settled`, `semantics/slir/lower_aggregate.py`). A plain part of a view local that is an `Owned` argument goes into a temporary too when the call has an `Inout` operand (`xs[0].push(y[0])` with `y` a view of `xs[0]`): the call can change the owner, and the region of the view ends before it (`read_out_of_view`) |
| `Field` read | a place: `Copy` of `Field(place, index)`, with the index of the typecheck row; a field of a field is a projection of the projection. A base that is a constant with an aggregate value is a `Static` (8.4): the field is a `Copy` of the projection of the `Static`, and nothing is copied. A base that is no other place (a new value, any other constant) goes into a temporary of the statement first, and the field is a `Copy` of the projection of the temporary; the statement drops the temporary at its end (rule 2). An owning field in a `let` is a view local (8.2) in a region over the root of the place, and a view of a temporary keeps the temporary in a hidden owner local of the block. When the temporary is the answer of a call under a `??` that takes it (`get_w()??.name`), the hidden owner local is the payload of the `??`, not the answer (`_taker_of`, `semantics/slir/lower_views.py`); in a borrowed position (a `Guaranteed` argument, a part of an interpolation) an owning field is a `Copy` of the place |
| a field write (`p.x := v`) | the new value first, then the store into `Field(place, index)`. A new value that is `and` or `or` goes into a temporary first, because its left operand is written before its right operand reads the place (rule 6). A new value that is not a constant also goes into a temporary first when an open region has an owner that overlaps the place (`DropPlacement.is_lent`): the new value holds the last use of the view, so the region ends before the store. Over an owning field, rule 6 of 8.10: the new value goes into a temporary unless it is a constant, then `Drop(Field(place, index))` of the old field before the store, which moves the temporary (`part_write`) |
| `Destructure` | one `Field` place per target, at its path: a binder is a new local of the block, written with the `Copy` of its element. A `let` form reads a place of the value where it is; any other value goes into a temporary of the statement first. For `Place` targets the value always goes into a temporary first, then each place from left to right is rebound (rule 6 of 8.10): a local, or a field, as a field write. `_` writes nothing. Over a value that owns, the row of `borrow` (7.9) decides (`semantics/slir/lower_takes.py`). An OWNED value (`MOVE` or `ADOPT`): the place of each `Place` target is evaluated first, from left to right (its indexes and their checks), then each binder and each place of a plain element takes the `Copy` of its `Field` place, then each `_` over an owning part drops that part, then each binder and each place of an owning element takes the `Move` of its `Field` place: a local drops its old value first (rule 6), and a field or an element drops its old part. So the moves of the parts of the one root stand last in one block (8.13), and the value is spent whole and gets no drop (8.13, "no local is ever partially moved"). A destructure that moves no part keeps the value whole in its temporary, which drops at the end of the statement. An owning binder gets its flag after its write. A BORROWED value (`REJECT`) is read where it is (a view of a temporary keeps the temporary in a hidden owner local of the block, as a `let` does), and each binder of an owning element is a view local (8.2), written with the `Copy` of its `Field` place, in a region over the owners of its `Loan` rows, or over that hidden owner. A plain element is a `Copy` in both cases. A `Place` target of an owning element that is a `Guaranteed` parameter drops its old value only when the callee owns it (8.10, rule 5), and one that is a `poke` address local drops the old value at its address (rule 8), as its rebind does |
| `StorageRef` (a `var`) | the place `Global(symbol, ty)`: the symbol of the global row of typecheck, and the declared type of the `var`. A read by value goes into a temporary of the statement first, because any call of the statement can change a `var` (`counter + bump()` reads `counter` before the call); a by-address argument, a receiver and a value that its statement stores at once read the `Global` where it is. A slice of a `var` is a view (8.7), which owns nothing: its read gets no temporary. A rebind is an `Assign` into the `Global`, and a field write and an element write an `Assign` into its projection; a plain `var` drops nothing. A `var` that owns (8.4) is read in a borrowed position (a `Guaranteed` argument, a part of an interpolation) as a `Copy` of the place, a shallow load and no deep copy, with no temporary, because a temporary would own a second copy of the value. Its rebind is `Drop(Global)`, then the `Assign` (8.10, rule 6), and the write of an owning field or element of it drops the old part first, as for a local. A by-address use reads the `Global` where it is, and so does a `match` scrutinee, which no temporary copies. No exit drops it. A region over a `var` (a `let`-borrow of it, a lent iterator over it, a bare binder of its payload) names the `Global` as its owner |
| `Take` | with a `move` row (on the `Take`, or on the `Field` of a `nom` argument): the operand is the `Move` of `Field(local, index)`, and the `Drop(Field(local, i))` of each other owning field of the receiver stands right before the statement that consumes the operand (the call or the store, 8.10 rule 3), after every other operand of that statement: an exit before it (the error path of a `Try` in a later argument) finds the local whole and drops it whole. Two or more takes of one local in one statement (`f(nom w.a, nom w.b)`, `Pair(nom w.a, nom w.b)`) are one take: the local moves one time, and a field drops only when no take of the statement moves it. The `Move` spends the whole local (8.13): it gets no drop, so `drop()` does not run (`borrow-model.md` §10c; `semantics/slir/lower_takes.py`). A `Take` with any other row is its place |
| a variadic tail | one temporary `T[]` local for each call: ONE `Aggregate(AggArray)` of the values of the tail, in the written order, an owning value a `Move` of its temporary, a plain value a `Copy` or a constant (8.7), and the local is the argument of the call with the convention of the tail parameter, `Guaranteed` (7.4): it drops at the end of the statement. An empty tail is the empty array `{0, 0, null}`. A bloom `arr...` makes no temporary: the argument is the place of its source, `Guaranteed` (`slir/lower_variadic.py`) |
| a `string` argument to an `i8*` callee | a `Guaranteed` operand of the call. The emitter makes the C copy at the call (`emit_cstr_arg`) and frees it right after the call (8.6): the copy lives for the call alone, so no SLIR local holds it and no drop of 8.10 reads it. `run()` stays the one exception |

`destroy` of an `Own` field, and `destroy` through a `poke Own@(T)` parameter, lower as a
destroy of the place.

A condition (of an `If` or a `While`) is evaluated in a scope of its own, whose
temporaries die before the `SwitchInt`. A condition that is no local and no constant goes
into a `bool` local: it gets `StorageLive` before its first write, and `StorageDead` at the
top of each block that its `SwitchInt` goes to (the rule of rustc); an exit inside the
condition (the error path of a `Try`) ends it too. So each target of that `SwitchInt` is a
block that only the switch reaches: an `If` with no `else` sends its zero edge to a block
of its own that goes to the join, and a `While` sends its zero edge to a block of its own
that goes to the exit, which a `Break` reaches too. Only a local that its own block writes
and that the terminator of that block alone reads gets no storage marker: the local of a
`Discriminant`, and the `bool` local of a test of a `match`. The locals of a bounds compare
follow the same rule: the `u32` casts of the index and of the length, and the `bool` that
the switch reads, are written and read in their own block alone.

A declaration cannot write a field of a reference type
([CE2415](../error-catalog.md#ce2415)), and a generic instance over a borrow has one:
`Box(peek x)` gives `T` the type `peek i32`, and `Maybe.Some(peek x)` gives a payload that
type. A marked part is no consuming position: `borrow` borrows its place for the statement,
and a part that is no place is [CE2404](../error-catalog.md#ce2404). In SLIR the part of an
`Aggregate` at such a field or payload is the operand of the place, at the type of the place,
and the emitter stores the address of the place (`_part`, `backend/slir/values.py`). No
address local holds it, because a `Copy` of an address local reads the value behind it. A
read of the field through a method or an operator has no arm.

A `Match` evaluates its scrutinee in the scope of the match statement. A place (a local, a
field, an element) is read where it is, with `Copy` in each test. A new value, and a scrutinee that
the match takes (`consumes`), go into a temporary of the statement: each test reads the
temporary, and the statement drops it at its end, or at the exit of an arm (a `return`, a
`break`, a `continue`). A constant of an enum goes into a temporary too, because a
`Discriminant` reads a place. A get-out of a slot of a place (`match m.get(k):`, 8.6) with a
`peek` or a `poke` binder in one of its arms goes into a temporary of the type `Maybe@(T*)`, with
the call of its `address_of` row. The payload of its `Some` is then
`Deref(Field(Downcast(temporary, "Some"), 0))`, for each test and each binder of every arm, a
bare one too. The region of a binder is over the root of the container (`Lowering.walk_owners`); in a map walk
it is over the field place of the map.
The same match with no reference binder reads the value.

The pattern of an arm gives one or more PATHS. A path is the list of the tests of the
pattern, depth first and from left to right, and the binders that it writes, each with its
place. An `Or`, at any depth, gives one path for each alternative. The test of a variant is a
`Discriminant` of its place into a local and a `SwitchInt` on that local with one case, the
tag of the variant; the tests of its items follow, each at the place
`Field(Downcast(place, variant), index)`. A tuple pattern tests nothing itself; the tests of
its parts follow, each at the place `Field(place, index)`. The test of a literal or of a
range is the test above, on a `Copy` of its place, at the type of that place. A binder and
`_` test nothing. In a chain, a failed test goes to the first test of the next path of its
arm, else to the first test of the next arm; after the last arm it goes to the trap RE2023
(8.8). An arm with a path of no test (`_`, or an arm with a `_` alternative) has no test,
and it is the last arm (CE2041, CE2118).

The binders of an arm are locals of the scope of its body. A bare binder gets `StorageLive`
and the `Copy` of its place: over a plain payload it is an ordinary local, and over an
owning payload it is a view local (8.2), which gets no drop: its region is over the field
place of the scrutinee (the temporary of a new value, or the part of a tuple literal),
or over the owners of the open regions of that root when the root is a view local (a
`match s.split_once(":")`, a `match` of a `let` of a view), which owns nothing and whose
region can end at the top of the arm (`owners_of`). An open region keeps the field place of
each owner (`OpenRegion.owners`), so a binder of a nested `match` has a region over the same
place as the outer binder, at any depth: in `foreach(p in h.xs.iter())`, a binder out of
`p.split_once(",")` is a view of `h.xs`, and a change of `h.t` is no change of its owner
(#1614). The region goes from the write of the binder to its last use (the liveness on SLIR), and a
binder with no last use has no live region. A `nom` binder of an owning payload is an owning local of
the scope of the arm, written with the `Move` of its place, and its flag follows its write;
the arm takes the variant whole, so its root (a temporary of the match statement) is moved
one time for all the `nom` binders of the path (8.13). A path writes its other binders first
and its `nom` binders last, so no binder reads a part of the root after the take (8.13). A
`nom` binder of a plain payload is a `Copy`. An arm that takes nothing out of a temporary
that another arm takes drops that temporary at its end, after the exit of its scope
(`drop_on_path`), so the arms that reach the join leave it moved; an arm that leaves by a
`return`, a `break` or a `continue` drops it by its state. A view local, an address local
and the owning local of a `nom` binder have ONE write on each path (8.13). So in an arm whose
two or more paths write a binder of an owning payload, or a `peek` or `poke` binder, each
path writes the binder one time, in the block of that path, and the paths join at the arm
body, which is lowered one time. The `Loan` rows of the binder (7.9) are over the root of
the place of the binder on each path: the scrutinee, or the part of a tuple literal that
the path reads (`(W.A(x), _) | (_, W.A(x))` gives two owners). Each path writes the
`BeginBorrow` of each owner of the region, with ONE id for the region on every path, before
its write, so the paths that meet at the arm body bring the same open regions by their ids
(8.6), and at the body the region is over the owners of every path. A `nom` binder in an alternative
takes the variant whole on its path, as a plain arm does. When the paths take from two
temporaries (two parts of a tuple literal: `(W.A(nom x), _) | (_, W.A(nom x))`), each
temporary that some paths take and some do not gets a drop flag (8.10, rule 4): each path
writes it after its binders, `false` where the path takes the temporary and `true` where it
does not, so the temporary is unknown at the body, and the end of the arm and each exit from
it drop it by its flag. Each path writes its binders in the order of the
first path, with its `nom` binders last, and starts from the state before the paths, so
each path gives the same ids to its regions and the same state to the body (an internal
error if two paths give two moved sets or two sets of region ids). With one path, the block of the
body writes the binders first. With two or more paths that write a binder, each path ends in
a block of its own that writes the binders of that path and goes to the body. Each arm body
is a scope of its own, and each arm starts from the state of the locals after the scrutinee.
The arms that reach their end meet at the join, as the blocks of an `If` do. The first test
is in the block of the scrutinee. The blocks are made in source order: for each arm of a
chain, the blocks of its tests after the first, the blocks of its paths that write binders,
the block of its body, then the block where its last test fails (the first test of the next
arm, or the trap); the blocks inside the body of an arm come after these. With one switch,
for each arm in source order, the blocks of its paths that write binders, then the block of
the arm. The join is made after the arms, and no join is made when no arm reaches it.

Four SHIR nodes vanish at this boundary: `Try`, `Interp`, `Destructure` and `Take`. They
are kept in SHIR only so that `typecheck` and `borrow` can report against the source. `Expand` never reaches it.

### 8.10 Drop placement

Eight rules. They encode the two drop regimes (a local moved on every path has no drop; a
local moved on some paths has a drop flag), the rebind order of 4.6, the loop's own
locals, and the locals that own nothing, and nothing else:

1. Each local that is not `_0` or a parameter gets `StorageLive` right before its first
   write, and `StorageDead` at each exit of its scope: a temporary at each exit of its
   statement, and a named local and its flag at each exit of its block, after the drop of
   the local (rule 2). The local of a condition and the local of a `Discriminant` follow
   the rule of 8.9.
2. `Drop(place)` is emitted on every exit path of the owning scope, before `StorageDead`,
   newest declaration first (reverse declaration order). On the path of a `return`, the
   value goes into `_0` FIRST and the drops come after it, because the value can read a
   local that the scope exit frees. A statement is the owning scope of its temporaries: a
   temporary that nothing moves drops at the end of its statement, the newest first, and
   on the path of a `return` its drop comes before the drops of the enclosing scopes.
   So each of these drops at the end of its statement: a discarded call result
   (`xs.pop()` as a statement), the temporary receiver of a method call in an
   interpolation (`println("{mk().is_some()}")`, with one hole or more), and the temporary
   receiver of a method call in a `let` initializer
   (`let i32 x = mk(3).ident() + mk(4).ident()`). The receiver of `realise` and of `err`
   is no such temporary: the call takes it, so it drops at the read on each path that moves
   nothing out of it (8.9), before the rest of the statement runs.
3. A local that is moved at an exit gets no drop at all. SLIR lowering tracks the state of
   each owning local along its own walk, and the `move` rows of `borrow` are the ONLY
   source of a move: lowering never classifies a use again. A `move` row at a `LocalRef`
   of the local (`move LocalRef(<local>)`) or at a capture of it marks the local moved at
   the statement that consumes the operand (the call or the store), never where the
   operand is built: an exit between the two (the error path of a `Try` in a later
   argument) still drops the local. The same holds for a temporary that is read with
   `Move`, and a move of a projection (`move ((_3 as Ok).0)`, a field take `move (_3.0)`)
   moves its local. Where one path of `realise` or `err` moves a projection of a temporary,
   the other path drops the temporary and marks it moved (`drop_on_path`), so the paths
   meet with one state, and so does an arm of a match that takes nothing out of a
   temporary that a `nom` binder of another arm takes (8.9). The
   declaration of a local and each rebind of it mark it live. At an exit, a live local gets
   `Drop` and a moved local gets nothing; at a rebind, a live old value drops and a moved
   one drops nothing (rule 6). While every path that reaches a point gives a local one
   state, that state decides: on the straight line the state is exact (a local that is
   moved, rebound and moved again needs no flag). A local whose state differs between the
   paths that meet at a join gets a flag (rule 4); after the join its state is UNKNOWN. A
   loop header is a join too: the entry and each path back to the header (the end of the
   body, a `Continue`) meet there. A second move of a moved local, and a move of a local
   whose state is unknown, change no state: each is a use after a move, which the check
   of a move on SLIR reports (`slir/borrowck/moves.py`, 8.13), and such a function goes to
   no verifier. A move of a parameter that the function does not own is an internal
   error: `borrow` refuses it.
4. A local gets a `bool` flag local where its state differs between the paths that meet
   at a join (rule 3); on the straight line it needs none.
   The flag is set `true` at the declaration (set again on each loop iteration and at
   each rebind), set `false` at each move site, and where the state of the local is
   unknown its drop becomes `DropIfSet`, at a scope exit and at the drop of the old value
   of a rebind (rule 6) alike. Where the state is exact, the state decides, as in rule 3:
   a live local gets `Drop`, a moved one nothing. The flag is the local right after its
   local; the flag of a parameter comes after the last parameter, and it is set `true` at
   the entry for an `Owned` parameter and `false` for a `Guaranteed` one (rule 5). The flag is set
   `true` right after the statement that declares its local,
   after the temporaries of the statement die, and right after the store of a rebind. It
   is set `false` right after the statement that moves its local, before the temporaries
   of the statement die, and before each jump to another block, so that each path into a
   join carries the flag of its own state. At each exit the flag gets `StorageDead` after
   the drop of its local and before the `StorageDead` of the local. The walk finds a local
   that needs a flag only at the join, after its declaration and its moves, so lowering
   records the local and lowers the body again, until a walk finds no new local; a local
   whose state at a loop header differs from the state that a path back brings is
   recorded with the loop, and the next walk starts the header with that state unknown.
   The open borrow regions have the same rule (#1687): a loan that a path back brings to the
   region of a view, because the loop rebinds the view (S9), is recorded with the loop
   (`BackEdgeLoan`), and the next walk starts the header with that loan in the region. So a
   view that the loop makes out of the rebound view has the owners of each path into the
   header.
   The lowering reads no answer of `borrow` to find a flag: `DropPlacement.join`
   (`slir/drops.py`) is the one place that decides it, and no later pass changes a `Drop`
   into a `DropIfSet`. A local moved on no path gets `Drop`, a local moved on some paths
   gets `DropIfSet`, and a local moved on every path gets no drop.
5. A borrow never drops. `Guaranteed`, `InGuaranteed` and `Inout` parameters never drop
   the value of the caller; an `Owned` parameter drops in the callee. A `Guaranteed`
   parameter starts NOT OWNED, in the state "moved" of rule 3: a rebind of it (rule 6)
   makes it owned, and from there it drops at each exit as a local does. Where a path that
   rebound it meets a path that did not, it gets a flag (rule 4), which is set `false` at
   the entry.
6. An `Assign` to an owning place that may hold a live value drops the OLD value, and the
   order is normative (4.6): compute the new value FIRST, then `Drop` the old, then store.
   The source may alias the value about to be freed. A rebind through a `poke` parameter
   follows the same rule, through the pointer. The state of rule 3 decides whether the old
   value is live: a live one drops and a moved one drops nothing, and the store makes the
   local live. When the old value is live, the new value goes into a temporary first,
   unless it is a constant, and the store moves the temporary (`_2 = ...`, `Drop(_1)`,
   `_1 = move _2`). A new value that is `and` or `or` always goes into a temporary first,
   because its left operand is written before its right operand reads the old value. A
   new value of a local or a `var` that an open region has as an owner also goes into a
   temporary first, unless it is a constant: the new value holds the last use of the view,
   so the region ends after the temporary and before the store. A
   rebind of a `Guaranteed` parameter drops the old value only when the callee owns it
   (rule 5): the first rebind drops nothing, because the old value is the caller's. A
   rebind of an `InGuaranteed` parameter does not reach SLIR: `borrow` refuses it. The
   concat peephole (8.9) is the one rebind with no `Drop` of the old value: the append of
   the string family takes the old value in place. The
   write of an owning field or element (`p.x := v`, `a[i] := v`) follows the same order:
   the new value into a temporary, unless it is a constant; then each index of the place
   and its bounds check; then `Drop(Field(p, i))` or `Drop(Index(a, i))`; then the store,
   which moves the temporary. A field and an element always hold a value, so the old part
   always drops. A rebind of a `Global` that owns (8.4) follows the same order: the new
   value into a temporary, unless it is a constant; then `Drop(Global)`; then the
   `Assign`, which moves the temporary. A `Global` always holds a value, so the old value
   always drops, and it gets no flag. Rule 2 does not apply to a `Global`: no scope exit
   drops it.
7. The hidden iterator local of a `Protocol` or an `IteratorValue` loop, and the item that
   the loop owns, are owning locals of the loop scope under rules 1 to 4: the end, a
   `break`, a `return` and the `??` of a binder all reach a `Drop`. A walk in place has no
   hidden local and drops nothing. A lent iterator is still dropped: it borrows its source
   and owns its value, and its `drop_fn` frees only what the state owns.
8. A view local (8.2) never drops, at an exit and at a rebind alike: it owns nothing, and
   its owner drops the value. It gets `StorageLive` and `StorageDead` by rule 1, and no
   flag. The `_0` of a function with a `peek` return holds a view too, and the callee never
   drops it. An address local (8.2) never drops either: its storage is the place of
   another value. A write through a `poke` address local follows rule 6 through the
   address, as a rebind through a `poke` parameter does.

### 8.11 A worked example

The source:

```sushi
fn decorate(nom string name) string | StdError:
    return Result.Ok("{name}!")

fn shout(nom string msg) ~:
    println(msg)

fn greet(nom string name, bool loud) ~ | StdError:
    let string msg = decorate(nom name)??
    if (loud):
        shout(nom msg)
    return Result.Ok(~)

fn main() i32:
    let string name = "Mostly Harmless"
    let Result@(~, StdError) done = greet(nom name, true)
    if (done.is_ok()):
        return 0
    return 1
```

In `greet`, `msg` is moved on one path and not on the other, so it needs a drop flag.

**SHIR**: a tree, `Try` intact, no drops, no blocks. The printer shows side-table answers
in place: `Free(@decorate)` and the conventions are `TypeckResults` facts (7.3), and `move`
and `adopt` are the answers of `borrow` (7.10). SHIR has no line for the flag of `msg`: SLIR
lowering finds it at the join (8.10, rule 4). This is the
`--dump-shir` text of `greet`:

```text
ShirBody greet
  params : [(_0 "name": string, Owned), (_1 "loud": bool, Guaranteed)]
  locals : [_2 "msg": string]
  block  :
    Assign(LocalRef(_2), adopt Try(adopt Call(Free(@decorate), [(move LocalRef(_0), Owned)])), is_init: true)
    If(LocalRef(_1), then: [ExprStmt(Call(Free(@shout), [(move LocalRef(_2), Owned)]))])
    Return(adopt EnumInit(@Result, "Ok", [adopt Lit(Blank)]))
```

The printer writes one line for each statement, and a declaration keeps its `@`. SHIR
counts its locals from `_0`. SLIR gives `_0` to the return slot and gives ids to its
temporaries, so the ids of the two levels differ (`msg` is `_2` in SHIR and `_5` in SLIR).

**SLIR**: this is the `--dump-slir` text of `greet`, as the compiler writes it:

```text
fn greet(_1: string @owned, _2: bool @guaranteed) -> Result@(~, StdError) {
    let _0: Result@(~, StdError)
    let _3: Result@(string, StdError)
    let _4: i32
    let _5: string                         // msg
    let _6: bool
    let _7: ~

  bb0:
    StorageLive(_3)
    _3 = call @decorate(move _1 @owned)
    _4 = discriminant(_3)
    switchInt(copy _4) -> [0: bb1, 1: bb2, otherwise: unreachable]

  bb1:
    StorageLive(_5)
    _5 = move ((_3 as Ok).0)
    StorageDead(_3)
    StorageLive(_6)
    _6 = const true
    switchInt(copy _2) -> [0: bb4, otherwise: bb3]

  bb2:
    _0 = Result::Err(move ((_3 as Err).0))
    StorageDead(_3)
    return

  bb3:
    StorageLive(_7)
    _7 = call @shout(move _5 @owned)
    _6 = const false
    StorageDead(_7)
    goto -> bb4

  bb4:
    _0 = Result::Ok(const ~)
    DropIfSet(_5, _6)
    StorageDead(_6)
    StorageDead(_5)
    return
}
```

The printer writes one comment only: the source name of a local (`// msg`). The other
locals are the return slot `_0`, the result of `decorate` (`_3`), its discriminant (`_4`),
the drop flag of `_5` (`_6`) and the unused result of `shout` (`_7`). `bb1` is the `Ok`
path, `bb2` is the `Err` path where `??` propagates, `bb3` is the `loud` path, and `bb4`
is the join. In `bb4` the `return` writes `_0` first, and then the drops of the scope exit
run (8.10, rule 2).

The SLIR of `shout` and `main` shows three more facts:

```text
fn shout(_1: string @owned) -> ~ {
    let _0: ~
    let _2: ~

  bb0:
    StorageLive(_2)
    _2 = call builtin println@(string)(copy _1 @guaranteed)
    StorageDead(_2)
    _0 = const ~
    Drop(_1)
    return
}

fn main() -> i32 {
    let _0: i32
    let _1: string                         // name
    let _2: Result@(~, StdError)           // done
    let _3: bool

  bb0:
    StorageLive(_1)
    _1 = const "Mostly Harmless"
    StorageLive(_2)
    _2 = call @greet(copy _1 @owned, const true @guaranteed)
    StorageLive(_3)
    _3 = call builtin result.is_ok(copy _2 @guaranteed)
    switchInt(copy _3) -> [0: bb2, otherwise: bb1]

  bb1:
    StorageDead(_3)
    _0 = const 0_i32
    StorageDead(_2)
    Drop(_1)
    StorageDead(_1)
    return

  bb2:
    StorageDead(_3)
    goto -> bb3

  bb3:
    _0 = const 1_i32
    StorageDead(_2)
    Drop(_1)
    StorageDead(_1)
    return
}
```

- `println` is a built-in call (`call builtin println@(string)`), not a call of a
  declaration.
- A string bound from a literal owns no heap. The local `_1` takes `const "Mostly
  Harmless"`, and the `nom` argument of `greet` is a `copy` with the convention `@owned`,
  not a `move` (the carve-out of 8.13, the rule of an owned copy).
- The condition of an `if` that is a call goes through a `bool` temporary (`_3`), and the
  `switchInt` reads that temporary.

Read `bb3` and `bb4` together. The conditional move is a `bool` local and a `DropIfSet`:
plain statements that a test can read. That is the design in one screen.

### 8.12 What SLIR removes from the backend

| Concern of a backend that reads the AST | In SLIR |
|---|---|
| `MoveTracker` and its LLVM-keyed sets | `move` operands and `Drop` statements |
| drop flags by name string | `DropIfSet` with a real local |
| cleanup registries keyed by name and by AST node identity | `Drop`, placed by the rules of 8.10 |
| scope-exit cleanup during emission | `Drop`, placed by the rules of 8.10 |
| `classify()` at three emit sites | `Copy` / `Move`, written at lowering |
| `emit_foreach` protocol matching | `LoopKind`, already resolved in SHIR |
| `dispatcher.py` deciding the callee kind | `Callee`, already resolved in SHIR |
| three call kinds | one `Call` statement |
| `??` control flow at emit time | `Discriminant` + `SwitchInt` |
| mode resolution at emit time | one `Convention` on the call |
| semantic type inference at emit time | every local is typed |
| borrow-region derivation | `BeginBorrow` with its loans |
| iterator state placement read from two stamps | the `heap` field of `AggIterator`, written at lowering |

The backend has none of the concerns of the left column.

The region of a view comes from the `Loan` rows of `OwnershipResults` (7.9): `borrow`
decides what each view reads, SLIR lowering writes the `BeginBorrow` from those rows, and
the check of a view on SLIR (8.6) finds where each region ends. The iterator-state row
comes from the heap decision of `OwnershipResults` (7.9): SLIR lowering writes it into the
`heap` field of `AggIterator` (8.7), and the emitter of the row of the source builds the
state on the stack or in a heap block (`backend/slir/iterators.py`,
`backend/runtime/iterator_adapters.py`).

What is NOT in this table: monomorphization, which stays on the AST (9.1), and the per-type
emitter families, which stay (9.7).

### 8.13 The verifier

Runs on every compile, in the analysis. `SlirStage.lower_body` (`semantics/slir/lower.py`)
lowers each body, then `SlirStage.check_body` verifies each `SlirFunction` and each function
that it lifts (`SlirVerifier.verify`, then `verify_function` in `semantics/slir/verify.py`), and
only then records the function in the `SlirProgram` (`SlirProgram.record`). So the backend never
receives a function that the verifier did not check. A failed rule is the internal error CE0158.
Before the verifier, `check_body` runs the check of a move (`slir/borrowck/moves.py`) and the
check of a view (`slir/borrowck/views.py`): they give the diagnostics of a use after a move
(CE2405, CE2435, CE2406) and of a view, and a function with such a fault goes to no verifier. So
the verifier has no rule of a use after a move.

The check of a move keeps, for each local, the events of each path. A move ends its whole
local. A `destroy` ends a PLACE: the event holds the local or the part of it, and a `destroy`
through an address local ends the place that the reference names too (`touches.through`). A
use that overlaps the place of the event is CE2406, and a write of the place, or of a value
that holds it, ends the event. A sibling part stays valid. A drop of the place reads nothing,
because the storage holds no value. A drop of a value that
holds it is a use when a `drop()` of the program runs there. `slir/borrowck/destroys.py`
answers which places a call destroys, and refuses a place that the dataflow cannot follow to the
end of its life ([CE2450](../error-catalog.md#ce2450)): an `Index`, because the index is not
always known; a capture, which the next call of the lambda reads; a part of a `Global`, which
each function can read; and a part of the state of an `Iterator.new`, which the next `next()`
reads.

A join takes the union of the events. A read, a move or a drop of a PART of a local that a path
moved is a use too. A write of the whole local, its `StorageLive` and its `StorageDead` end its
events. The `Drop` and the `DropIfSet` of a whole local are no use, because the drop placement
drops a local by its state (8.10). A `Move` of a part moves its root, and the disjoint parts of
one take are legal by the rule of the verifier below. A read that the lowering gives no span of
its own has the span of its statement: a use inside that span, of the same local after the same
move, is the one fault there. A move of a local that a path moved is a fault, and in a loop it is
the move of the next round: the use and the move are one operand. Such a move gives the local no
new event, so a later use names the first move.

**One move is one error** (`moves.one_error_per_move`, #995, #1443, #1640). A READ IN PLACE is a
use in the statement of the move that the source writes before the move, and that a later SLIR
statement makes: it reads or takes the local where it is, after the move ran. Two takes of one
call, a store after its value, and a read that has only the span of its SLIR statement are no read
in place (#1620).

- When the check of a view reports the move, its reads in place are notes of that error. The reads
  in place of any other move make one CE2401.
- A move or a `destroy` that the check of a view reports, and a move with a read in place, give no
  error for a later use in the same statement.
- When the view is the walk of a `foreach`, the error at the walk also stands for a use that comes
  round the back edge of the loop: a use that the source writes before the move, or the move
  itself. A use after a `destroy` is an error in each round.
- A move of the next round of any other loop, and a use in a later statement, are errors of their
  own.

What a callee destroys is the DESTROY SUMMARY (`slir/borrowck/summary.py`), made one time for
the whole program, after the last body is lowered and before the first one is checked. The
answer for a function is the set of the places of its `Inout` parameters whose `destroy` event
is live at a `return`: the dataflow of the check of a move gives it. So a function that writes
a new value into the place destroys nothing, and a `destroy` on one path counts. The answers
go back along the calls to a fixed point, and a path has a most length, so a recursive type
has an end. The key of a function is its symbol. A call asks one question:

- a `Direct` callee: the function of the symbol.
- an `Indirect` callee: each function whose value the program takes at the type of the value.
  An initializer of a constant or a `var` takes a value too. The target is not known, so CE2406
  says that the call can destroy the place, with a note at the declaration of one function that
  does: the first in the order of the symbols (`DestroySummary.destroyers_in`).
- the `next()` of an `Iterator.new`: the function of its symbol.

**In a template, the copies decide.** The check of a template asks only for a target that the
template knows. In its SLIR a generic callee has no instance, so `Direct.template` names the
declaration, and the template of the callee answers. A generic function or method of a consumed
library has no check body, so the summary has no answer for it, and the fault is found in the
copy. A call with any other target gets no answer and gives no error there: a method of a type
parameter (a constraint, a superperk, the `Self` of a default body), a default method on a
generic target, a function value, the `next()` of a generic type. The same is true for a
`drop()` of a type that only the copy knows. Each copy has one known target for the call, and
the check of the copy gives CE2406 or CE2450, with a note at the call that asked for the copy
(`Monomorphizer.asked_by`) and at the call that started its chain. So the two codes are in the
per-instance remainder ([checked-generics.md](checked-generics.md), 8.2), a template with no
copy is not refused for such a call, and an implementation in a program cannot break a template
that the program does not use. The value of a function that only a template takes is no target:
a copy takes it again.

A body that the gate stops has no SLIR, so a call of it destroys nothing until its own error
is fixed; the compile fails for that error. A reused unit has no SLIR either: its record holds
its answers, and the questions that it asked (semantic-passes.md, "Reuse").

The verifier checks:

- every local is typed, and every `Place` type-checks against it
- every `Downcast` names a real variant of the place's enum
- no read and no `Move` of a local that holds no value on a path: before its first write,
  or after its `StorageLive` or its `StorageDead`; a read after a `Drop` and a drop after a
  `Move` break the rule `one drop or move on every path`
- no `Move` of a place that holds an `Index`: an element never moves (8.4)
- a `Drop` of a part (a place whose outer projection is a `Field`, an `Index` or a
  `Downcast`): its root is a local that is no view and that holds a value on every path, and
  the type of the part owns; a payload owns when one of its values owns. It does not change
  the state of the root
- no `Drop` of a `Deref`, or of a place under one: a reference owns nothing, so nothing
  drops through it
- a `DropIfSet` is of a `Local` alone: its flag guards a local. A `DropIfSet` of any other
  place breaks the rule of the flag
- a `Drop` of a `Global` (8.4): only directly before an `Assign` into the same
  `Global`, and a `Drop` of a part of a `Global` only directly before an `Assign` into the
  same part, and the type of the place owns. No `DropIfSet` of a `Global`. The dataflow does
  not read a `Global` (`verify_globals.py`)
- a `Move` of a sub-place (a `Field`, a `Downcast`) is a `Move` of its root local, and
  no local is ever PARTIALLY moved: lowering drops the sibling owning fields first (8.9,
  `Take`), or the sibling payloads of a pattern take, because an arm takes the variant
  whole (`borrow-model.md` S10b); a `Try` payload has no sibling. So the root is spent
  whole, and the owning-local rule below reads the root. One take can move two or more
  parts of one root: the binders of a `Destructure` of an owned value, two or more
  `nom` binders of one path of a pattern, and two or more field takes of one local in one
  statement. So a `Move` of a sub-place of a root that a
  `Move` of another sub-place moved EARLIER IN THE SAME BLOCK is legal when neither place
  is a projection of the other (the parts are disjoint). A read of a disjoint sub-place IN
  THE STATEMENT OF THE TAKE is legal too: one call can move one field and read another
  (`take(nom x.bytes, x.flag)`). A read in a later statement is a use after a move, which
  the check of a move reports (CE2405), with the same rule of disjoint parts. A part that a
  `Drop` of the take frees is not disjoint: a read or a `Move` of it stays a use after a
  move. A write, a `StorageLive`, a `StorageDead` or a `Drop` of the root ends that
  permission, and so does the end of the block. Any other read or move of the root after a
  part move is a use after a move. At the
  end of a take (a write, the storage or a drop of the root, or the end of the block), each
  owning part of the root that the take does not move has a `Drop` earlier in the block, of
  the part or of a part that holds it; a struct, a tuple and the payload of a variant split
  into their fields. A lent part of the answer of the step of an iterator (the `peeks` of
  the `Iterator@(T)` of the callee, 4.4) owns nothing of its own and needs no `Drop`. The
  rule `one drop or move on every path` reports it after each other rule of the dataflow
  (`verify_flow._missing_part`)
- no `Move` out of a `Global`: a `Global` is never a `Move` operand, also when it owns
- no change of a constant (`READ_ONLY`, 8.4): no write, no `Move`, no `Drop` and no
  `DropIfSet`, no `Inout` argument and no `Ref` with `poke` has a place whose root is a
  `Static` (`verify.py:read_only`)
- the `ptr` quarantine: no `ptr`, and no type that holds one (`Maybe@(ptr)`), is a
  parameter or the return of a public function that is not an extern. `public_signatures.py` stays
  the language rule (CE5002, CE5008), and the verifier only checks it again
  (`verify_quarantine.py`). The rule reads the return slot and each parameter of a function
  whose declaration, found by its symbol, is `public`: a free function or an extension
  method. A method of a perk implementation and a conversion carry no marker, and each is as
  visible as its target type. The verifier does not read the visibility of a type, so it
  does not check them: `public_signatures.py` alone holds the rule for those two kinds
- every block ends in exactly one terminator, and every `BlockId` exists
- every `Drop` targets an owning type
- every owning local reaches exactly one of: a `Drop`, a `DropIfSet`, or a `Move` on
  every path. A `Guaranteed` parameter that owns starts with the value of the caller
  (8.10, rule 5): it is read, and nothing drops it or moves it while it holds that value;
  a write gives it a value of its own, and from there the rule holds for it
- `_0` holds a value on every path to a `return`
- a `peek` return: a `Copy` of an owning value other than a `string` into `_0`, as the
  value or as a part of an aggregate, only when `_0` is a view local, that is, when the
  declaration of the function returns `peek`; and then no `Drop` of `_0` in the function.
  This is the one owning place that a view can be copied into. A `string` is the carve-out
  of the `Owned` argument: a string bound directly from a literal gets `ADOPT` and owns no
  heap (7.9). So the verifier passes a `Copy` of a `string` into a `_0` that is no view
  local, and `borrow` refuses the return of a borrowed string (CE2411)
- a region (`BeginBorrow`) names one local; the check of a view (8.6), not the verifier,
  decides where a region ends and refuses a change of an owner in it
- every argument `Convention` matches the callee's declared parameter, with one
  carve-out: the tail of a `var_arg` extern has no declared parameters, so the rule
  applies to the declared prefix only. For a `Builtin` callee of a container method, the
  declared parameters are the answer of `receiver_convention` for the receiver and of
  `argument_conventions` for each argument (8.3). For a `Builtin` callee of a `Result` or a
  `Maybe` method, they are the answer of `receiver_convention` for the receiver and the
  mode of the row of the method for each argument: `map_err` and `or_err` take the
  receiver `Owned`, the error value of `or_err` is `Owned`, and the function of `map_err`
  is `Guaranteed`. For an `Indirect` callee, they are the parameter modes of the
  `FunctionType` of the operand (8.6). For the
  `concat_in_place` row of the string family (8.3, 8.9), the receiver is `Inout` and the
  one argument is `Guaranteed`. For the `cursor_next` row of the
  `hashmap` family (8.6, 8.9), the map is `InGuaranteed` and the cursor is `Inout`. An
  `address_of` row (8.6) has the conventions of its method, and its destination is a pointer;
  the row of a get-out of a slot has an `InGuaranteed` receiver, and its destination is a
  `Maybe` of a pointer
- no `Copy` of an owning value into an `Owned` argument, except a `string` and a function
  value: a named function owns no heap, and `borrow` adopts it (7.9). A string bound
  directly from a literal also owns no heap and gets `ADOPT` (7.9). So a `nom` argument
  of such a string is a `copy` with `@owned`, not a `move` (the example of 8.11)
- no second owner by a copy (`SECOND_OWNER`, `verify_flow._no_second_owner`): no `Assign`
  of a `Copy` of an owning value into a local that gets a `Drop` or a `DropIfSet`, because
  the two owners free one value (#1652). A `string` and a function value are the carve-out,
  as for the `Owned` argument above
- a call of a `BuiltinMethod` has a receiver operand, the first operand
- no `Binary` carries `and` or `or` (8.9)
- a switch on an integer: the operand of a `SwitchInt` is an integer or a `bool`, and each
  case value is in the range of its type, with no value two times
- a switch on a tag: when the operand of a `SwitchInt` is the local that a `Discriminant` of
  its own block writes, each case value is the tag of a variant of that enum
- an enum value: a `Discriminant` reads a place of an enum type, and an `Aggregate` of a
  variant, an rvalue or a constant, names a variant of its enum type and gives one part for
  each value of its payload, of the type of that value
- a struct value: an `Aggregate(AggStruct)` or an `Aggregate(AggTuple)` rvalue, and a constant
  `Aggregate` with no variant and of no array type, is of a struct type and gives one part for each
  field, of the type of that field. One check of the parts serves an enum value and a
  struct value
- an array value: an `Aggregate(AggArray)` is of a `T[N]` or a `T[]` type and gives the
  parts of each run (8.7): a value of the element type, an `i32` count and an `i32` first
  value of a sequence, whose element is an `i32`. The value of a `RunRepeat` is never a
  `Move`: the run borrows it. The counts of a `T[N]` are constants that add up to `N`. A constant
  `Aggregate` of a `T[N]` gives one part for each element, of the
  element type
- a length and a slice: `Len` reads a `T[N]`, a `T[]`, a `List@(T)` or a `string`, and
  `Slice` reads a `T[N]` or a `T[]` with two `i64` bounds. `CharRange` reads a `string`
  with one or two `i64` bounds, into a local of the type `CHAR_RANGE`. `CharDecode` reads a
  `string` with two `i64` bounds, into a `char` local
- an index: the index of an `Index` place is an `i32`. The element of a `List@(T)` has the
  type `T`: the verifier reads the type argument of the instance with
  `instance_type_arguments`, over the struct and enum tables that `SlirStage.check_body`
  gives it, and checks the place as an element of a `T[]` is checked. A `List` with no
  readable type argument breaks the rule of the typed places
- a view: a local that a `Slice` writes is of a `T[]` type, no other statement writes it,
  and nothing moves or drops it. No statement copies a view into an owning local: that
  local would drop storage that the view does not own
- a view local (8.2): a `Copy` or a `Slice` of a place writes it, or a call that answers a
  view. The `_0` of a `peek` return is a view local too. A view local owns nothing: a drop or
  a move of it (at its root or at a part), an `Owned` argument that takes an owning part of
  it, and a write of it by no copy, are CE0158 (the rule `a view`, `VIEW` of
  `verify_rules.py`). A `Copy` of a plain part (an `i32` element of a view of `i32[]`) takes
  nothing from the owner, so an `Owned` argument takes it. The regions of a view local are the
  `BeginBorrow`s that name it (`view`, 8.6). Which write of a view local is legal, and where
  its region ends, are the check of a view (`borrowck/`), not rules of the verifier
- a loan of each view: the check of a view (8.6) reads the loans that the lowering wrote, and
  a view with no loan is silent there. So each value of a view that a statement reads has a
  `BeginBorrow` of the view, before the write or between the write and the first read, that
  names an owner of each place that the value reads. When the value reads a view, the
  region covers each loan that the view has on each path to the statement, the back edges of
  a loop included (#1687). A view is a view local, an address local
  or a lent iterator (also in a `Result` or a `Maybe`). `NO_OWNER` of `verify_loans.py` has
  one row, with its reason, for each owner that needs no loan: a constant, a temporary, and
  an iterator that a call with no owner argument answers. A call of a function that answers an
  iterator with no region is not judged, because SLIR does not say whether such an iterator owns
  its storage. The answer of a
  step of a walk has no region: the region of each binder names the iterator. The rule is
  CE0158 (`a loan of each view`, `VIEW_LOAN`)
- the owners of a region cover the view: a second opinion on the owner list that the lowering
  writes. A forward dataflow (`borrowck/provenance.py`) computes the PROVENANCE of each value:
  the storage places that an address in it can point into. It reads what each statement does,
  and no owner list. Where a value and a region of the view meet (the write in an open region,
  or the `BeginBorrow` after the write), the region names each place of the provenance, a
  place that holds it, or reaches it through an address local or the regions of a view that it
  names. A constant needs no loan, and a temporary needs none while it lives: a `Drop` of one
  that a later statement reads through a view breaks the rule too. A `spine` region names the
  container of its length, or the map that its cursor steps. A disagreement is
  a fault of the lowering or of the dataflow, never of the program: CE0158 (`COVERED_VIEW`).
  The origin of an address is a `Ref`, a `Slice`, a shallow copy of a value that owns, and the
  `address_of` and `cursor_next` rows. A copy, a slice, a part and an aggregate keep the
  provenance, and a join of two paths takes the union. Of a callee the dataflow reads facts of
  the callee only: the sources of a `peek` return (`borrowed_return.source_positions`, from the
  declaration), and the rows of `method_effects.py` (`VIEW_ANSWERS`, `gives_an_address`). A
  built-in family, a built-in method or an intrinsic that can give an address and has no row
  is CE0158, never an empty provenance
- no frame address in the return slot: at each `return`, the provenance of `_0` holds no local
  of the function, no inline storage of a parameter that comes by value, and nothing that a
  `nom` parameter owns. What an iterator parameter walks reads as storage of the caller. CE0158
  (`FRAME_ADDRESS`)
- an address local (8.2): ONE `Ref` writes it on each path, and a `Ref` writes a local,
  never a part of one. It is never the place of a `DropIfSet` as a
  whole and never `Move`d, at its root or at a part; the write of an owning part drops the
  old part through the address (8.10, rule 6). It is the place of a `Drop` as a whole only
  at a rebind through it: the next statement of the block writes the local (8.10, rules 6
  and 8). Its `Ref` comes before each use of it on every path
- a capture place: in the body of a lifted lambda, the place `Field(_1, k)` of a
  capture is never moved out of, and the environment `_1` is never written as a whole, because
  a caller can call the closure two times or more. Each part of an `AggClosure` after its
  `FnRef` is a `Copy` or a `Move` of a place: lowering takes it from the `Ownership` row of the
  capture (7.9). A store into one slot is legal: a rebind of a capture stays
  for the next call (`n := n + 1` in a lambda), with the `Drop` of the old value of the slot
  when it owns (`verify_values.capture_places`). The verifier checks the parts of each
  `AggClosure`: the first part is a `FnRef` constant, one part follows for each field of
  `env`, and each of them is a `Copy` or a `Move` (`verify_values.closure_value`)
- an iterator value: an `Aggregate(AggIterator)` has the parts of its row (8.7): one for
  `IterElements`, `IterMapView`, `IterNew`, `IterEnumerate` and `IterCloneEach`, one for
  `IterText` and a second one, the delimiter, for `IterText` of `split`, two for
  `IterRange`, `IterMap`, `IterFilter`, `IterZip`, `IterTake`, `IterSkip`, `IterStepBy`,
  `IterChain`, `IterTakeWhile` and `IterFlatMap`. The part of a lent cursor is a `Copy`
  of the place of its container, and the part of an owned cursor is a `Move` of it. The
  first part of `IterNew` and of each adapter row is a `Move`, and so is the second part of
  `IterZip` and of `IterChain`, the second iterator. The text of `IterText` is a `Copy`
  when it is lent and a `Move` when it is owned, and its delimiter is a `Move` only when the
  state took it; a constant text or delimiter is legal in each form
  (`verify_values.iterator_value`)
- a stack-state iterator never leaves: a local that an `Aggregate(AggIterator)` with
  `heap: false` writes, and each local that it moves into, never reaches `_0` and is never
  the operand of an `Owned` argument (8.7), except the iterator of a consumer
  (`Builtin(iterator <name>)`): the consumer walks it to its end in the same function
- a numeric cast: every `Cast` goes between two numeric types, or casts a value to its own
  type (a conversion is a call, never a `Cast`)
- a constant in range: every `Int` constant holds a value in the range of its integer type
  (8.5)
- every `Trap` code is a registered RExxxx, with one operand for each printf conversion of
  its registry text, of the type that the conversion takes (8.8): `%d` an `i32`, `%.*s` a
  `string`. A conversion of another kind and a `Move` operand are refused
- a drop flag: the flag of a `DropIfSet` is a `bool` local, and each local has one flag
  only: every `DropIfSet` of a local names the same flag
- every statement and terminator carries a `Span`

One more rule holds before the verifier runs, and it is a rule of the SLIR stage, not of
the verifier: no function comes from a body with the origin `TemplateCheck` (9.1, 4.3). The
stage refuses such a body with the internal error CE0000 (`lower_function`,
`semantics/slir/lower.py`).

**The modules.** The verifier is eight modules of `semantics/slir/`. `verify.py` holds the
entry (`SlirVerifier.verify`, `verify_function`) and the structure check, statement by
statement. `verify_calls.py` holds the checks of a call: the conventions of a `Direct`
callee (`declared_params`), the conventions of a container static (`argument_conventions`),
the receiver operand of a built-in method, the conventions of a method of a family of
`RULED_EFFECT_FAMILIES` (`receiver_convention` and `argument_conventions`), and no copy of
an owning value other than a `string` into an `Owned` argument. `verify_arrays.py` holds the
checks of an array value (the parts of each run, and no `Move` of a repeated value), of a
length and a slice, and of the `Drop` of a part (an owning type, off a local that is no
view; the dataflow reads its root). `verify_flow.py` holds the dataflow of the moves and the
drops: a read of a local with no value on a path, one drop or move of an owning local on
each path, and no second owner by a copy. A read or a move after a move is not a rule of the
verifier: it is the check of a move (`slir/borrowck/moves.py`). `verify_regions.py` holds
the rules of a view local and of an address local (rules `a view` and `an address local`): a
view local owns nothing, and one `Ref` writes an address local on each path, before each
use. Where a region ends, and a change of an owner in a region, are the check of a view
(`slir/borrowck/`, 8.6), not rules of the verifier. It runs after the structure check and
before the dataflow of the moves and the drops, which does not read a view local.
It also refuses a read of a view through a slice or a reference of a local whose storage ended
on a path (rule `no use of a local outside its storage`, `borrowck/storage.py`, #1685).
`verify_loans.py` holds the rule `a loan of each view`, right after it. `verify_provenance.py`
holds the two rules that read the provenance, after it. `verify_values.py` holds the checks of a function value and of an iterator
value: the conventions of an `Indirect` call, the capture places, the parts of an
`AggClosure` and of an `AggIterator`, and the stack-state iterator. `verify_rules.py` holds
the names of the rules, which the seven others share. The
SLIR stage gives the verifier each
function that the lowering finished, on every compile, before the function meets the next
stage. A failed rule is the internal error CE0158, at the span of the statement, with the
name of the function and of the rule. The structure comes first, statement by statement;
then a dataflow over the CFG gives each local, at each point, the set of states that the
paths to the point give it (no value, live, moved, dropped), with the value of its drop
flag, and a join takes the union. The rule of the drops reads: on each path from the write
of an owning local (the entry, for an `Owned` parameter) to the end of its storage, to a
write over it, and to a `return`, the value is moved or dropped exactly one time. A
`DropIfSet` is the drop of the paths where its flag is true, and the paths where its flag
is false must have moved the local; so a flagged local can reach a plain `Drop` where its
state is exact, and a `DropIfSet` where it is unknown (8.10, rule 4). A borrowed parameter
never drops and never moves the value of the caller, and an `Inout` parameter holds a value
again at the `return`. A `Guaranteed` parameter starts in the state "moved" (8.10, rule
5): a write over it makes it live, and from there the rule of the drops reads it as an
owning local. A `Trap` ends the program and needs no drop. A read or a `Move` of a local in
the state "no value" is refused, and so is a `return` on a path where `_0` holds no value.
The declared parameters of a `Direct` callee come from the function table (`funcs.by_unit`),
which the verifier reads at each call, so a generic instance that a later body declares is
found too. A `Direct` callee whose name is a written name `<type>.<method>` finds its row in
the extension table instead: the record of that method whose `method_symbol` is the symbol
of the callee, with the convention of its `self` first for an instance method
(`declared_params`, `verify_calls.py`). A `Direct` callee whose link name and
name are a declaration of the external table (`ExternalTable.by_link_name`) is a C
function: each declared parameter has the convention of its declared mode, and a
variadic extern has `var_arg`, so the rule compares its declared prefix alone. A `Direct`
callee whose written name is `<source>.as` is a conversion: it has one `Owned` parameter,
the `nom self` of its body, and its symbol is the symbol of `as` on that source with the
target after it (`conversion_symbol`). `as` is a reserved word, so no other method has the
name. A `Direct` callee with no row is CE0158. A free function, a method or a static
of the build, a conversion and a C function have a row. Each row has one symbol: the symbol of its name in its unit (`function_of`). A `Drop` of a
field, an element or a payload is the drop of a part, a `Drop` through a `Deref` is refused,
and a `DropIfSet` of a place that is no `Local` is refused, so no drop is a shape that the
verifier does not check. A projection of a `Global` is checked against the type
that the `Global` carries. The negative case of each
rule is a pytest test over a hand-built function (`tests/unit/test_slir_verifier.py`,
`tests/unit/test_slir_verify_regions.py` for the view locals and the address locals,
`tests/unit/test_slir_verify_loans.py` for the loans of the views,
`tests/unit/test_slir_verifier_globals.py` for the drop of a `Global`, and
`tests/unit/test_slir_verifier_libraries.py` for a library callee), because a correct
lowering makes none.

The verifier holds the contracts that a backend that reads the AST guards with an internal
error at each emit site: one gate, one message, one source location, asked once.

---

## 9. Decided questions

### 9.1 SHIR is monomorphic

Fact 4.3 is the evidence. A template IS checked where it is written, but the check is a
copy at opaque type arguments, run through the same three body passes. So the template
check needs no polymorphic IR: its copy is one more `ShirBody`, with `origin:
TemplateCheck`, and it stops before SLIR.

What code generation needs is per instance: the consume-or-copy decision, the drop set,
the derived methods, the layout and E3 all depend on the concrete type. A polymorphic SHIR
would still need a per-instance pass for all of them, before SLIR. It would add a level and
remove nothing.

Consequences: `monomorphize` keeps its position and keeps working on the AST. SHIR is
built per copy. The generic inference gaps are not a part of this design (section 3).

### 9.2 The copy fixpoint stays

Follows from 9.1. After the per-unit loop, `_check_array_extensions`
(`semantic_analyzer.py`) runs a fixpoint bounded by `MAX_NEW_TYPE_ROUNDS` rounds that make
a new type, plus one round for each template, because a finite chain of different templates
makes one new type for each link: it drains the extension copies that a first call cut,
places the array-template perk copies and the late function bodies, and `_check_copies` runs
`scope`, `typecheck`, `lift` and `borrow` over each one with the home unit's passes. Each
copy is lowered to SHIR when it is placed, with its own side tables (7.3). The point is in
`_check_copies`: after the `scope` run of each copy and before its `typecheck` run, with the
passes of the home unit, as the per-unit loop lowers a unit after `scope`. A copy is a body of
its home unit, and a unit lists its copies in the order of their names, which hold the type
arguments, never in the order of the fixpoint.

The fixpoint checks the copies grow-first (`instance_growth.GrowFirst`, #1527), and so does the
early worklist of the function copies (`monomorphize_all_functions`). A copy whose chain holds
a smaller copy of its template is checked alone and first, and the copies that its body asks
for are checked in the order of the calls. The other copies are checked in rounds, as before,
and only a round counts toward the bound. A chain that grows without end thus reaches the
refusal of the growth rule after about `MAX_GROWTH` copies, and not after every copy of
`MAX_GROWTH - 1` levels. A growing copy that only calls with a CE0151 of its template ask for
(`Monomorphizer.askers`, `reported_calls`) is refused in silence, with no check of its body.

A monomorphized instance carries its declaring unit, so the SLIR functions group into one
module per unit (8.2), and the per-unit `.o` cache keys on the same fingerprints.

### 9.3 Two hierarchies, not one node set with levels

MLIR's dialect trick works because every level shares one shape: regions of blocks of
operations. **SHIR is a tree and SLIR is a control-flow graph.** They do not share a shape.

A shared node set would need every node to be valid in both a tree and a graph. That is
exactly the overloading that section 1 identifies as the problem, put back one level up.
The duplicated walking and printing code is the smaller cost.

### 9.4 The `.slib` format does not change

A `.slib` ships Sushi text and a manifest, and the consumer compiles the text. It is not
touched.

Shipping **SLIR** in a `.slib` would be a backend-neutral binary format, and the header
already has a `KIND` byte. That is a real option, and it is not a part of this design.

### 9.5 The constant evaluator stays on the AST

Fact 4.7. Constants are a **declaration-level** concern, evaluated on the AST during
`collect`. SHIR carries `ConstRef(id)` and the value is already computed. The evaluator
never needs a SHIR reader, and there is no second evaluator. The fold of a readable value
inside a body (7.4) reads SHIR, but it is no evaluator: it reads a constant from the table
and calls the one integer operator kernel that the evaluator calls.

### 9.6 A printer, and no parser

`--dump-shir` and `--dump-slir` are in the same family as `--dump-parse`, `--dump-ast` and
`--dump-ll`. The printer renders types in the source spelling (`Result@(T, E)`), through
`display_type`.

The printer is what makes the compiler testable below end-to-end (section 2): a lowering
test asserts on printed SLIR text, with no `cc` and no running binary. It is also the
practical way to review a change of the lowering.

The output is **deterministic**, because a golden file needs it: ids are assigned in
traversal order, side tables print in id order, and no printed line depends on the
iteration order of a dict or on `PYTHONHASHSEED`. A golden file that flakes trains people to
re-bless it.

No parser. Nothing needs to read SLIR back in, and a parser would be a second definition of
the IR to keep in step with the first.

### 9.7 The per-type emitters stay, and take operands

A large part of the backend is not tree-to-IR translation. It is a family of emitters per
type: the clone and destroy pair per type kind (`backend/lifecycle.py`), the equality, the
order and the string form (`backend/types/contracts.py`, `backend/types/display.py`), the
hash of a held value (`backend/types/value_hash.py`), the container method tables
(`LIST_EMITTERS`, `HASHMAP_EMITTERS`), the string method rows, the iterator sources and adapters (`backend/runtime/iterators.py`,
`backend/runtime/iterator_adapters.py`) and the runtime traps. Each is one seam, with a
gate.

These are not lowered from SHIR. SLIR calls them: a `Builtin` callee for a method family,
a `Direct` callee for a generated helper function, `Clone` for the one deep copy, `Drop` for
the destroy half, `Trap` for a run-time error. An emitter receives LLVM values for SLIR
operands and the semantic types of SLIR locals, and never an AST node. SLIR replaces the
statement, expression, ownership and dispatch layer; the emitter families stay (section 3).

Take `List.push` (`generics/list/methods_modify.py`). An emitter that reads an AST argument
does two jobs: it emits the argument and consumes it, and then it grows the buffer, stores
the element and adds one to the length. With SLIR the first job is gone, because lowering
has already made the argument an operand with `Move` or `Copy`. The second job is the
family's, and it stays.

**The door.** A family moves into SLIR only when a NAMED optimization needs to see inside
it, and only by its own decision. "SLIR would be more uniform" is not a reason. A move of a
family brings the low-level layer it needs (raw pointers, byte offsets, `memcpy` and
`realloc` intrinsics) into SLIR, and the decision must accept that cost.

### 9.8 `lift` writes a side table and rewrites nothing

The alternative is that `lift` replaces the `Lambda` with a reference and a closure
aggregate and cuts a new `ShirBody`. That rewrites SHIR after `typecheck` has run, and the
new nodes need types, so `lift` becomes a second writer of `TypeckResults`, against the
rule of 7.3, and a tree that one pass may rewrite is the overloading of 6.2 one level up.

So `Lambda` stays in the tree through `borrow`, `lift` writes `LiftResults` (7.9), and SLIR
lowering cuts the function and builds the closure (8.9).
