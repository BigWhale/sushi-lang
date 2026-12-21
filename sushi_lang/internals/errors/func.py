"""Function and declaration errors (CE01xx)."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


# CE0100 ("unsupported expression type: {expr}") is retired. Only the AST templates of an
# array literal, an index, a slice and `from` raised it; the SLIR emitter replaces them, and
# a construct that it does not handle is an internal error. The number is not reused.

# Function/header errors
_add(ErrorMessage("CE0101", Severity.ERROR,
    "duplicate function '{name}'",
    Category.FUNC, "Two functions share the same name in a compilation unit. A perk contract and a perk implementation follow the same rule (#1475): two methods of one name in one perk, or in one implementation, are this error, whether each is static or an instance method. The name is `<perk>.<method>`, and a note points at the first one. A name has one home on a type, so rename one of the two."))

_add(ErrorMessage("CE0102", Severity.ERROR,
    "duplicate parameter '{name}'",
    Category.FUNC, "A function, a method or a lambda declares the same parameter name more than once."))

_add(ErrorMessage("CE0103", Severity.ERROR,
    "missing return type for function '{name}'",
    Category.FUNC, "Function header must specify an explicit return type."))

_add(ErrorMessage("CE0104", Severity.ERROR,
    "missing type annotation for constant '{name}'",
    Category.FUNC, "Constant declarations must specify an explicit type."))

_add(ErrorMessage("CE0105", Severity.ERROR,
    "duplicate constant '{name}'",
    Category.FUNC, "Two constants share the same name in a compilation unit."))

_add(ErrorMessage("CE0106", Severity.ERROR,
    "main() function must return a bare integer type (i8-i64, u8-u64), got '{type}'",
    Category.FUNC, "The main function answers the exit code of the program, so it returns a bare integer type and has no error channel: a '| E' on it, or a 'Result@(T, E)' return, is refused. A failure in main is handled in its body, with match or .realise(default), and answered as a code (docs/design/error-channel.md). Until the bare-function change every function answered an implicit Result@(T, StdError), and an Err from main exited 1 and printed nothing."))

_add(ErrorMessage("CE0107", Severity.ERROR,
    "{callable} must return a value on all code paths",
    Category.FUNC, "A body that answers a value or a Result must end in a return on every code path. The rule is one for a function, a lambda and an extension or perk-implementation method alike. A body with a channel ('| E', or an explicit Result@(T, E) return) answers a Result, so a `~` one ends with `return Result.Ok(~)` (#848). A BARE `~` body answers nothing, so it may reach its end (docs/design/error-channel.md). Until #824 a `~` function was exempt, and until #845 a channel method and a lambda were exempt: a body that reached its end answered a Result.Err that no source wrote. A lambda is named `lambda` and carets its own location; it named the internal symbol `__lambda_0` with no location until #846. An `expand` may run zero times, as a loop may, so a `return` inside it does not end the path. A loop may run zero times or `break`, so a `return` inside it does not end the path. The one exception is a `while (true)` (the literal `true`) with no `break` that leaves it: it leaves only through a `return` or a call that never returns, so it ends the path, as a `return` does, and the body needs no `return` after it. A `break` in a nested loop leaves the nested loop only, so it does not count. Until this rule, such a loop needed a `return` after it that never ran. The rule is judged once, on the template (#1070); until then a copy for an empty pack decided it, and named the copy."))

# Constant expression evaluation errors
_add(ErrorMessage("CE0108", Severity.ERROR,
    "{what} is not a compile-time constant",
    Category.FUNC, "Constant declarations must use compile-time evaluable expressions: literals, other constants, operators, casts, interpolation, and a struct or enum variant built from constants. Function calls, method calls, and variable references are not allowed. `{what}` names the expression as the source writes it (\"a function call\", \"a `from(...)` call\"); it printed the compiler's class name for the node until #1137."))

_add(ErrorMessage("CE0109", Severity.ERROR,
    "circular constant dependency detected: {chain}",
    Category.FUNC, "Constants cannot depend on themselves directly or indirectly."))

_add(ErrorMessage("CE0110", Severity.ERROR,
    "unsupported operation '{op}' in constant expression",
    Category.FUNC, "This operation cannot be evaluated at compile-time for constants."))

_add(ErrorMessage("CE0111", Severity.ERROR,
    "invalid type cast in constant expression from {from_type} to {to_type}",
    Category.FUNC, "Type cast is not allowed in constant expressions."))

_add(ErrorMessage("CE0112", Severity.ERROR,
    "division by zero",
    Category.FUNC, "The compiler can read this divisor, and it is zero. One compile-time arithmetic answers a constant and a body alike, so '10 / 0' is refused in both positions. Only a divisor the compiler can read is an error: a computed one -- a variable, a loop index, a call -- is ordinary code and no check is emitted around it. The message named the constant position until #709, where the body half was added: a body divided by a literal zero, emitted 'sdiv i32 1, 0' and printed whatever the optimizer left behind -- 2 at --opt none and a different number at O2, because LLVM makes the result poison."))

_add(ErrorMessage("CE0114", Severity.ERROR,
    "{message}",
    Category.FUNC, "A variadic '...T' parameter must be the last parameter, a function may declare at most one, and its element type must not be a reference (a dynamic-array element '...T[]' is allowed and moved per element)."))

_add(ErrorMessage("CE0115", Severity.ERROR,
    "variadic {what} not allowed in {context}",
    Category.FUNC, "Variadic parameters are only permitted in plain function definitions, not in perk methods or extension methods. A type pack '...Ts' is refused in the type-parameter list of a struct, an enum, an error type, an extension method and a static method: a pack has two halves, and only a free function has the parameter list for its value pack '...Ts name'. The caret is on the '...Ts'. When a method has a type pack and a value pack, the type pack is the one fault. The analysis stops after the refusal, so a written instance of the type or a call of the method adds no second diagnostic."))

_add(ErrorMessage("CE0117", Severity.ERROR,
    "{message}",
    Category.FUNC, "A type-pack parameter '...Ts' must be the last parameter, and a function may declare at most one type-pack."))

_add(ErrorMessage("CE0118", Severity.ERROR,
    "{message}",
    Category.FUNC, "A function cannot mix a v2 type-pack parameter '...Ts' with a v1 native variadic '...T'."))

_add(ErrorMessage("CE0119", Severity.ERROR,
    "malformed expand(...): {message}",
    Category.FUNC, "An `expand(a in args):` walks the value pack `...Ts args` of its own function, and it can stand in no other position. It is refused in a lambda body (a lambda is a callable of its own and has no type pack), in a body with no type pack (a concrete function, a generic function with no pack, an extension method, a perk method, a conversion), when the iterable is not a name, and when the name is not the value pack of the function. The rule is judged once, on the written body in the collect pass, so an uncalled template is refused too (#1070). The analysis stops after it, as it does after CE0147, because no copy of the body can be cut. Until #1070 the typecheck pass and the unroll each emitted this code in their own words, and a template that no call instantiated was not refused."))

_add(ErrorMessage("CE0120", Severity.ERROR,
    "{message}",
    Category.FUNC, "A bloom argument 'arr...' requires a variadic '...T' parameter and must be the sole, last trailing argument at the call site."))

# CE0121 ("could not resolve the concrete enum type for match pattern") is retired. It was the
# backstop of the AST dispatch of a pattern in the typecheck pass; the pass types a pattern on
# SHIR through one table now (`PATTERN_ARMS`), and a class with no row is an internal error
# there (docs/design/ir.md 7.3). The number is not reused.

_add(ErrorMessage("CE0122", Severity.ERROR,
    "generic type '{name}' is infinitely recursive - monomorphization exceeded the maximum depth",
    Category.TYPE, "A generic type instantiation nests without bound (e.g. a type parameter that grows on each self-reference), so monomorphization cannot terminate. A finite self-reference through an opaque pointer (Own@(T)) is fine; an ever-growing type argument is not."))

_add(ErrorMessage("CE0123", Severity.ERROR,
    "no hash emitter registered for kind '{kind}'",
    Category.INTERNAL, "The derive pass registered a hash() method whose LLVM emitter the backend never supplied. The backend types modules register their emitter factories at import; one of them failed to load."))

_add(ErrorMessage("CE0127", Severity.ERROR,
    "no clone emitter registered for kind '{kind}'",
    Category.INTERNAL, "The derive pass registered a clone() method whose LLVM emitter the backend never supplied. The backend types modules register their emitter factories at import; one of them failed to load."))

# CE0125 ("borrow checker has no arm for expression node") is retired. It was the backstop
# of the AST dispatch of the borrow pass; the pass walks SHIR through one table now, and a
# class with no row is an internal error at the span of the node (docs/design/ir.md 7.9).

# CE0143 ("a call behind a namespace has no parameter modes") is retired. The AST borrow
# pass read a stamp of the modes; the borrow pass on SHIR reads the convention of each
# argument from the TypeckResults row of the call (docs/design/ir.md 8.3).

_add(ErrorMessage("CE0131", Severity.ERROR,
    "'??' operator not allowed in {context}: it returns a bare value and has no error channel",
    Category.FUNC, "A callable has an error channel only when its signature writes '| E' or returns an explicit Result@(T, E) (docs/design/error-channel.md). A BARE function, method or lambda returns the value itself (CE2091), so a '??' has no Result return to propagate into. Handle the Result in the body with match or .realise(default), or write '| E' in the signature. For a written function or method body the collect pass emits it, so it fires once per declaration and covers templates nobody instantiates. A lambda takes its channel from its type, so the typecheck pass emits it there; a ?? inside a lambda whose type writes '| E' is legal in any body (#399). 'main' is bare, so this replaced the CW2511 warning for a ?? in main. A default body of a perk method follows the rule of a method (#1476): a ?? in a default whose signature has no channel is this error, at the perk."))

_add(ErrorMessage("CE0130", Severity.ERROR,
    "internal error: scope checker has no arm for node '{node}'",
    Category.INTERNAL, "The AST grew a statement or expression node the scope checker does not dispatch on. This used to be a SILENT fall-through (issue #245) - an unhandled statement got no scope analysis at all, invisibly, the same hazard class that the backstop of the borrow pass closes. Notably the expand(...) statement was skipped this way. tests/unit/test_scope_dispatch_is_total.py is the CI gate; this is the runtime backstop."))

_add(ErrorMessage("CE0133", Severity.ERROR,
    "method '{name}' declares {found}, but perk '{perk}' requires {expected}",
    Category.FUNC, "The '| E' channel is part of a perk method's signature (HANDLES.md ruling R1), so a contract that declares one and an implementation that omits it are the same mismatch read from opposite ends, as are two channels over different error types. Relational: the primary sits at the implementation and a note at the contract method. Before the channel existed this code refused every '| E' on a perk-implementation method, because the declared channel was otherwise silently DROPPED and the body's returns validated against a signature nobody had. A fallible perk contract -- a Reader or a Writer -- is what the channel was needed for. The CE0133 is the one diagnostic of the fault: a call of the refused method adds nothing, direct or in the copy of a generic body that calls it through a constraint (before #1511, that copy gave the internal error CE0149). The arguments of such a call are still checked."))

_add(ErrorMessage("CE0135", Severity.ERROR,
    "internal error: type substitution has no arm for {kind} node '{node}'",
    Category.INTERNAL, "The monomorphizer substitutes a type argument for every type parameter an instantiated body names. The walk handled a cast and a '??' and COPIED every other node, so a type parameter one level deeper survived and the internal name (T, U) was printed to the user (#602): a nested cast answered CE2014, explicit call-site type arguments answered CE2061, a lambda annotation answered CE2002 and a foreach item annotation answered CE2001. ONE code for TWO positions, expression and statement, because it is one fault. tests/unit/test_substitution_dispatch_is_total.py is the CI gate; this is the runtime backstop, in the shape CE0130 gives the scope checker."))

# CE0136 ("the AST walk has no arm for node") is retired. It was the backstop of
# RecursiveVisitor, the base of the AST statement and expression validators of the typecheck
# pass; the pass walks SHIR through one table now, and a class with no row is an internal
# error there (docs/design/ir.md 7.3).

_add(ErrorMessage("CE0138", Severity.ERROR,
    "main() takes one parameter, `string[] args`, or no parameter",
    Category.FUNC, "The entry point receives the command line as `string[] args` or receives nothing. The type and the name are both part of the rule, so `fn main(string[] argv)`, `fn main(i32 x)` and `fn main(string[] args, i32 x)` are refused at the parameter that breaks it. The parameter takes no mode: argv is a borrowed view that the runtime owns, so `nom string[] args` (main would free argv a second time at exit), `peek string[] args` and `poke string[] args` are refused too (#844). Until #825 the entrypoint pass checked no parameter list: the back end handed argv on to a parameter named `args` and filled every other parameter with a zero value, so `argv` was always an empty array and `x` was always 0."))

_add(ErrorMessage("CE0140", Severity.ERROR,
    "unreachable statement: the path ended before it",
    Category.FUNC, "A statement that follows a statement which always ends the path can never run: a `return`, a `break`, a `continue`, a call of a `!` function, an `if` with an `else` whose every arm ends the path, an exhaustive `match` whose every arm ends the path, and a `while (true)` with no `break` that leaves it. The arms can mix these forms. It is an error, not a warning (#854): dead code is a statement the author thinks runs. CE0107 and this rule read one path analysis (`semantics/shir/paths.py`) and ask two questions of it. This rule asks whether the next statement can run, so an arm that ends in a `break` or a `continue` ends the path for it. CE0107 asks whether the function can fall off its end, and there a `break` and a `continue` go on in the function. A `match` that is not exhaustive ends no path: its exhaustiveness error (CE2040, CE2074) is the one diagnostic, and the next statement is not dead (#886). It is reported ONCE per block, at the first dead statement, with a note at the statement that ends the path. Until #854 the statement compiled with no diagnostic and the backend dropped it in silence. Remove the statement, or move it before the one that ends the path."))

_add(ErrorMessage("CE0144", Severity.ERROR,
    "'{name}' is a type pack, not a value",
    Category.FUNC, "A type-pack parameter `...Ts args` is used only through `expand(a in args):`, which gives one value per element. The pack name is not a value in any other position: pack forwarding (`g(args...)`, `g(args)`) and pack indexing (`args[0]`) are not supported. The diagnostic is the one fault of that use, so the call that holds it gives no second diagnostic (#1109). Before this code the use was CE1001, which called a written parameter undeclared, and a call around it added CE2060 and CE0120. Walk the pack with `expand(a in args):`. A template is checked where it is written (#1070), so an uncalled template is refused too."))

_add(ErrorMessage("CE0147", Severity.ERROR,
    "'{name}' is a type pack: it names a type only in its `...{name}` parameter",
    Category.FUNC, "A type pack `...Ts` stands for any number of types, so its name is a type in ONE position: the trailing parameter `...Ts args`, which takes one argument per element. Everywhere else the name would have to be ONE type, and it is not: a parameter written `Ts x` with no `...`, a return type, an error type, a `let` type, an array element (`Ts[]`), a type argument (`List@(Ts)`), a cast and a lambda parameter are all refused at the declaration. Walk the values with `expand(a in args):`, or declare an ordinary type parameter `T` for a single value. Until #1167 a parameter `Ts x` was silently read as a second pack, so the call counted its arguments wrong, and a `let Ts y` in the body was the internal error CE0000 at the first call."))

_add(ErrorMessage("CE0134", Severity.ERROR,
    "static method '{name}' has no receiver",
    Category.FUNC, "A `static` extension method is called on the TYPE name (`Vec.at(3, 4)`), so nothing was called ON: there is no receiver to declare a mode for and none to read in the body. ONE code for TWO positions, because it is one fault -- a receiver mode in the signature (`extend Vec static at(poke self)`) and a mention of `self` in the body -- and the caret sits on whichever one was written. Drop the `static` marker to get an instance method, whose `self` is implicit, or take the value as an ordinary parameter. The rule is the same for a static perk method (#1475): a receiver mode in the contract (`static fn default(peek self) Self`) or in the implementation, and `self` in the body of the implementation or of a static default in the perk (#1476)."))

_add(ErrorMessage("CE0151", Severity.ERROR,
    "the copies of the {kind} '{name}' grow without end: this call names the copy '{instance}', which has a larger type argument",
    Category.FUNC, "A generic function, or an extension method that the compiler copies at the call site (an `extend@(T) T[]` method or a method with a method-level type parameter), is copied once for each list of type arguments. When the body of a copy calls the same template (directly, or through other templates) with a type argument that holds the earlier one (`grow(nom Box(x), n)` in `grow@(U)`), each copy names a new and larger copy, and the chain has no end. The value of a run-time argument has no effect: the copies are made at compile time. The diagnostic is at the call in the template body that makes the type argument larger, with a note at the first call that started the chain. The method copies of a generic-target perk implementation (`extend@(T) Wrap@(T) with P`, a default body of `P` included) are in the chain too: the instance of the target is the type argument, and a method that calls a method of `Wrap@(Wrap@(T))` makes a copy for a larger target. Then the diagnostic is at the call that asks for the copy, or at the method when no call asks for it (an operator). One chain gives one CE0151, also when it goes through two templates (two perk implementations that call each other). The rule reads the chain of each method of a perk copy, as it reads the chain of a generic function (#1518): two methods that each call themselves on a larger instance are two faults, two calls of one method and two methods that call each other are one, and a call that only reaches a growing method gets no CE0151 of its own. Until #1505 that chain ended in an internal error in the emitter. The rule is semantics/generics/instance_growth.py, and the chain is judged when the same template comes back eight times, each time with a larger type argument. The copies are checked grow-first (#1527): a copy whose chain already grew is checked first, so the first refusal comes after about eight copies, and the time does not grow with the count of growing calls. A growing copy that only reported calls ask for is not checked. The copy that the message names is the first copy that the rule refuses at that call in this order. When the chain starts in a deep copy of another growing chain, or when two calls name one copy, it can be deeper than the shallowest refused copy. A chain of different templates, or one that calls itself with the same type argument, makes no new copy and is not refused. CE0122 is the fault of a generic TYPE that nests without bound. Until #1212, #1213 and #1214 this was an internal error: a dropped method copy ended in the backend (KeyError), and a function copy chain ended in a Python RecursionError. Call the template with a type argument that does not grow, or keep the growing value in a type that does not change, such as an array or a `List`."))

_add(ErrorMessage("CE0152", Severity.ERROR,
    "{subject} is marked dont_panic, and this build does not allow it",
    Category.FUNC, "The `dont_panic because \"<reason>\"` marker removes the bounds check of each `[]` in the body that carries it, so an index out of range there is undefined behaviour and not the runtime error RE2020 (docs/design/dont-panic.md). Only three kinds of unit may write it. A bundled stdlib unit needs no flag (ruling D7). A unit of a build that passes `--dont-panic` may write it (ruling D8). A source library is parsed again in each build that uses it, so its marker meets this gate in the consumer's build, and the consumer must pass `--dont-panic` too: the consumer compiles the unchecked code, so the consumer consents (ruling D9). The message then names the library. A marked generic TEMPLATE of a library ships as source, so the consumer compiles it and must pass `--dont-panic`. The gate is read once per declaration, at the marker, in the collect pass. Pass `--dont-panic`, or remove the marker."))

# The `!` return marker (docs/design/never-return.md, #1325)
_add(ErrorMessage("CE0159", Severity.ERROR,
    "{callable} is marked `!`, and its body can reach its end",
    Category.FUNC, "A function marked `!` never returns, so no path of its body may reach the end of the body. Each path must end in a call of another `!` function, such as `exit` of `<sys/process>` or an extern marked `!`. The path predicate is the one of CE0107 and CE0140 (`semantics/shir/paths.py`): an `if` ends the path only when it has an `else` and each of its blocks ends it, and a loop does not end it, except a `while (true)` with no `break` that leaves it. The rule is judged once, on the template, as CE0107 is. Add a call of a `!` function at the end of each path, or give the function a return type."))

_add(ErrorMessage("CE0160", Severity.ERROR,
    "{callable} is marked `!`, and holds a `return`",
    Category.FUNC, "A function marked `!` never returns, so its body holds no `return`, with a value or without one. A `return` inside a lambda of the body is the return of the lambda, and is legal. Remove the `return` and end the path with a call of a `!` function, or give the function a return type (docs/design/never-return.md)."))

_add(ErrorMessage("CE0161", Severity.ERROR,
    "'!' marks the return of a function or of an unsafe external binding, and is not a type",
    Category.FUNC, "The `!` marker says that a call never returns. It is legal in one position: the whole return of a free function (`fn fail(string msg) !:`) or of an `unsafe external` binding (`fn exit(i32 code) ! = \"exit\"`). It is not a type, so the type of a parameter, a `let`, a field, a variant payload, a type argument, an array element and a cast refuse it, and so does the return of a function type (`fn(i32) -> !`) and of a lambda. The return of an extension method, a static, a perk contract method, a perk implementation method and a conversion refuses it too: the marker is for a function and an extern only. The builder reads the position as `~` and goes on. A later change can make `!` a bottom type (docs/design/never-return.md, section 6). Write `~` for a value with no content, or put the `!` on a function."))

_add(ErrorMessage("CE0162", Severity.ERROR,
    "a `!` return has no error channel",
    Category.FUNC, "A function marked `!` never returns, and an error return is a return, so `! | E` is refused. The declaration keeps the `!` and drops the channel. Remove the `| E`, or give the function a return type and keep the channel (docs/design/never-return.md)."))

_add(ErrorMessage("CE0163", Severity.ERROR,
    "'{name}' is marked `!`, and a '!' function cannot be a value",
    Category.FUNC, "A function marked `!` never returns. Its value would need the function type `fn(...) -> !`, and `!` is not a type, so the function is not a function value: a `let`, an argument, a field and every other value position refuse its name. Call the function as a statement, or pass a function that returns `~` (docs/design/never-return.md)."))

_add(ErrorMessage("CE0164", Severity.ERROR,
    "'{name}' is marked `!`, so its call stands only as a statement",
    Category.FUNC, "A call of a function marked `!` never gives a value, so the call is legal only as a statement of its own, where it ends the path. Every other position refuses it: an argument (also of another `!` call), a `let` initializer, an operand, a `return` value, the value of a `match` arm, a hole of an interpolation and the body of an expression lambda. The call reports nothing more, so the position gives no second diagnostic. Write the call as a statement on its own line (docs/design/never-return.md)."))

# The stdlib-only intrinsics (docs/design/string-representation.md)
_add(ErrorMessage("CE0165", Severity.ERROR,
    "'{name}' is an intrinsic for the standard library only",
    Category.FUNC, "Six built-ins are for the bundled stdlib only: `__sushi_string_repaired(nom u8[] b)`, the stdlib call of the one repair seam, and `__sushi_string_from_valid_bytes(nom u8[] b, bool is_ascii)`. The second one gives the buffer of the array to a `string` with no UTF-8 check. The caller must know that the bytes are valid UTF-8, and that they are all ASCII when `is_ascii` is true. `StringBuilder` keeps this rule in each of its methods, so its `finish()` gives a string with no second scan. Two more read bytes with no check: `s.__sushi_byte_view(i64 start, i64 size)`, a view of `s` at a byte offset, which can cut a character, and `bytes.__sushi_last_index_before(u8 v, i64 end)`, the last index of a byte below `end`, whose `end` must not be above the length. The fifth is `s.__sushi_ascii_bit()`, the cached ASCII bit of `s`: false can also mean that nobody knows, so use `is_ascii()`, which gives the exact answer. The sixth is `bytes.__sushi_index_of_from(u8 v, i64 start)`, which is `index_of_from` with no clamp of `start`, so `start` must be 0 to the length. A call in any other code would let a string hold bytes that are not UTF-8, or read past the end of a buffer. So only a bundled stdlib unit may call them (`Unit.may_use_stdlib_internals`), and no flag lifts this. The gate is in the typecheck pass, where the call resolves. Use `string.from_bytes(nom b)`, which checks the bytes and answers `string | Utf8Error`, or build the text with `StringBuilder`. Use a slice `s[a..b]` for a view."))
