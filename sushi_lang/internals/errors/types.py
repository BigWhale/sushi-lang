"""Type, array and struct errors (CE2xxx)."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


# Type Errors
_add(ErrorMessage("CE2001", Severity.ERROR,
    "unknown type '{name}'",
    Category.TYPE, "A declared type is not recognized by the compiler."))

_add(ErrorMessage("CE2002", Severity.ERROR,
    "type mismatch: cannot assign {got} to {expected}",
    Category.TYPE, "The right-hand side expression type does not match the declared or inferred left-hand side type."))

_add(ErrorMessage("CE2003", Severity.ERROR,
    "return type mismatch: got {got}, expected {expected}",
    Category.TYPE, "A function's return expression type does not match its declared return type. A generic body is checked where it is written (#1070): a value of a type parameter is not the declared return type `i32`, whatever a call gives for the parameter. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE2004", Severity.ERROR,
    "invalid operand types for operator '{op}'",
    Category.TYPE, "The operand rule of a bitwise operator, which is the only site that emits this: & | ^ ~ << >> combine or move BITS, so every operand must be an integer. A string has none, and a float keeps its own behind f64.to_bits()/f32.to_bits() -- the escape is to convert first, operate on the integer, and go back through from_bits(). The gate used to ask for a numeric type, which let a float through to the backend and turned a user's program into a CE0000 internal error."))

_add(ErrorMessage("CE2005", Severity.ERROR,
    "condition must be bool",
    Category.TYPE, "A condition takes a 'bool' and nothing else. Sushi converts no type to a truth value: an integer is not true when it is not zero, and a string is not true when it holds bytes. Write the question instead -- 'n != 0', 's.len() > 0'. This covers every condition position: an if, an elif, a while, an assert, and the operands of the logical operators and, or, xor and not. The operators were the hole until #532. They checked no operand at all, so 'not 5' answered 0 with C truthiness while 'if (5)' was refused, and a string, a float, a struct, an enum or an array operand reached the backend and became a CE0017 internal error -- the same shape #449 removed from the comparisons. A Result@(T, E) or a Maybe@(T) in one of these positions is CE2516 instead, which names the predicate that answers for it."))

_add(ErrorMessage("CE2006", Severity.ERROR,
    "argument type mismatch at position {index}: expected {expected}, got {got}",
    Category.TYPE, "A function call argument type does not match the corresponding parameter type. The position or count argument of a built-in method (`get(i)`, `insert(i, v)`, `with_capacity(n)`) is an index position, which takes any integer type (docs/adr/0001-index-width-i64.md); the text then gives the expected type as 'an integer'. A generic body is checked where it is written (#1070): an argument of a type parameter is compared with the parameter of the callee as written, so `T` is not `i32` whatever a call gives for it. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6). A `List@(T)` is lent as a `T[]` at a plain or a `peek` parameter of the type `T[]`; at a `nom` or a `poke` parameter it is this error, and the help gives the lend rule, because the callee must not grow or free the list. The lend rule is docs/design/slices.md section 3.4."))

_add(ErrorMessage("CE2007", Severity.ERROR,
    "missing type annotation for variable '{name}'",
    Category.TYPE, "Variable declaration with 'let' requires an explicit type annotation."))

_add(ErrorMessage("CE2008", Severity.ERROR,
    "undefined function '{name}'",
    Category.TYPE, "Function call references a function that was not declared. This is for a name that no unit and no linked library declares: a name a library declares and keeps is CE3005 (#469). It is also the answer for a method call that the receiver type does not have, for every receiver kind. An `Iterator@(T)` has the methods `.clone()`, which copies its cursor (#1259), `.next()`, which reads one item, the adapters `map`, `filter`, `enumerate`, `zip`, `clone_each`, `take`, `skip`, `step_by`, `chain`, `take_while`, `flat_map`, `fold`, `partition` and `collect` (#1228), and each extension method of an `extend Iterator@(...)` target; every other method on an iterator is this error. Until #1228 an iterator had no adapter, and `.clone()` was its one method. A range has one method, `.rev()`, and the AST builder folds it into the range; any other method on a range is CE2122. `0..n.rev()` is the range `0..(n.rev())`, so its method is on the i32 `n`, and that is this error. Until #1136 a call on an iterator was not checked, and the backend stopped with an internal error and no location. In a generic body (#1070), a method on a type parameter is one that a constraint of the parameter promises, and nothing more. The help names the perks that declare the method; add one of them to the constraints of the parameter: `@(T: Hashable)`. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6). A static method of a perk called on a value of a type parameter is this error too, and the help says to call it on the type parameter: `T.default()` (#1475)."))

_add(ErrorMessage("CE2009", Severity.ERROR,
    "wrong number of arguments: '{name}' expects {expected}, got {got}",
    Category.TYPE, "A call has the wrong number of arguments: a function, a method, a static or a built-in. The text names the callee as written and no noun, because one code serves every callee kind, and it states the counts with no noun, so the text agrees in number for a count of one (#764). The four bulk-copy array methods (`extend`, `extend_range`, `s`, `ss`) reported this fault with the internal CE0023 until #764. The built-in `List@(T)`, `HashMap@(K, V)`, `Own@(T)`, `Maybe@(T)` and `Result@(T, E)` methods, and the `List` and `HashMap` statics, reported it with CE2053, CE2016 and CE2502 until #799; their counts are one table per family now (`MethodFamily.arity`). A call in a generic body is counted where the template is written (#1070), also when no call instantiates the template."))

# Array-specific errors
_add(ErrorMessage("CE2010", Severity.ERROR,
    "array size must be a positive integer literal, got {size}",
    Category.TYPE, "Array type declaration requires a positive integer literal for size."))

_add(ErrorMessage("CE2011", Severity.ERROR,
    "array literal has {got} elements but declared type expects {expected}",
    Category.TYPE, "Array literal element count must match declared array size."))

_add(ErrorMessage("CE2012", Severity.ERROR,
    "array index {index} is out of bounds for array of size {size}",
    Category.TYPE, "An index the compiler can read is past the end of a fixed array, in `a[i]`, in `a[i] := v` and in `a.get(i)`. The index is read through the constant evaluator: a literal, a named constant (`a[K]`) and an expression of them (`a[K + 1]`). A local of the same name as a constant shadows it, and an index that names a local is not read. A named constant was not read until #1137, so `a[K]` compiled and trapped at run time (RE2020). A negative index is CE2056."))

_add(ErrorMessage("CE2013", Severity.ERROR,
    "array element type mismatch: expected {expected}, got {got}",
    Category.TYPE, "Array literal element type does not match declared array element type."))

_add(ErrorMessage("CE2014", Severity.ERROR,
    "invalid cast from '{source}' to '{target}'",
    Category.TYPE, "Type cast is not allowed between the specified types. In a generic body (#1070), a cast of a value of a type parameter is refused where the template is written: a type parameter is no numeric type. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE2015", Severity.ERROR,
    "constant '{name}' cannot use dynamic array type",
    Category.TYPE, "Constants must use compile-time types. A dynamic array is not allowed at any depth of an array type: `i32[]`, `i32[][2]` (a fixed array of dynamic rows) and `i32[2][]` are all refused. A fixed array of fixed rows (`i32[2][3]`) is a constant. A `var` can hold a dynamic array."))

# CE2016 ("method '{method}' expects {expected} argument(s), got {got}") was RETIRED by
# #799. It answered a miscount on a built-in HashMap, Own, Maybe or Result method, while
# an array, a string, a derived method and a function answered the same fault with CE2009.
# One fault is one code: a built-in method miscount is CE2009, read from the family's
# count table (`MethodFamily.arity`).

_add(ErrorMessage("CE2017", Severity.ERROR,
    "invalid repeat count in an array literal: {reason}",
    Category.TYPE, "A repeated element is 'value; count', and the count is a count of elements: a positive integer the compiler can read. That is a literal in any base, the name of an integer constant, or an expression of them -- the same reader a fixed array size uses. One code carries every way it can go wrong, because they share one rule and one fix, which is the precedent CE2099 sets for an array size. A count of zero spells nothing and Sushi has no zero-length array, so the lower bound is one. The count is read at the typecheck pass, so unlike an array size it may name a constant of ANOTHER unit."))

# CE2018 ("a repeated element cannot be of type '{type}', which owns heap memory") was
# RETIRED by #478, Ruling 7. It refused '[towel; 3]' because N copies of an owning value
# would need N-1 deep copies and the compiler never inserts one. That stopped being true
# when #479 gave '.fill()' a per-slot 'copy_out': the language then answered one question
# two ways, since 'a.fill(towel)' was legal beside 'from([towel; 2])', which was not. A
# repeated value is now a BORROW and each slot takes its own copy. Its own doc anticipated
# this -- "no case needed it when Ruling 2 went in, and the rule relaxes without breaking a
# program". The const path has no case left either: a constant cannot name a local, so a run
# there can only repeat a literal, and a constant array of string literals already worked.

_add(ErrorMessage("CE2019", Severity.ERROR,
    "invalid range in an array literal: {reason}",
    Category.TYPE, "A range element fills the slots it spans: '0..5' is five elements and '0..=5' is six. A range always goes up, as in `foreach`, and '(0..5).rev()' fills the same five values, last first. A range whose readable bounds go down is CE2125. One code carries every way a range cannot fill slots, the way CE2017 carries every bad repeat count, because they share one rule and one fix. Two ways: a bound the compiler cannot read in a position that needs a readable LENGTH -- a fixed array, whose length is part of its type, and a constant, whose evaluator needs the values -- and a readable range that yields nothing, because Sushi has no zero-length array and '3..3' spells nothing. The escape for the first is `from()`, which carries its length in the descriptor and accepts any integer expression as a bound. A range has the type of its bounds (CE2121 for a bound of any other type), and it cannot carry a repeat count (CE2020)."))

_add(ErrorMessage("CE2020", Severity.ERROR,
    "a range element cannot carry a repeat count",
    Category.TYPE, "'value; count' repeats ONE value, and a range is not one value: it is already a sequence. '[0..2; 3]' has no reading a person would agree on -- three copies of the span, or a span of three -- so it is refused rather than given one. Write the repeat out as a plain element ('[0, 1, 0, 1]'), or use a range alone. CE2017 is the code for a count that is wrong; this one is for a count that has nothing to repeat."))

# Dynamic array-specific errors (compile-time only)

_add(ErrorMessage("CE2023", Severity.ERROR,
    "dynamic array method {part} mismatch for '{method}': expected {expected}, got {got}",
    Category.TYPE, "A built-in array method was called on a receiver it does not take, or with a copy source of the wrong type. `{part}` names which one is at fault: the RECEIVER when the method takes a dynamic array (`push`, `pop`, `insert`, `truncate`) or a `u8[]` alone and the value is another kind -- a fixed array cannot change its length -- and the ARGUMENT when the source of a bulk copy (`extend`, `extend_range`) is not an array of the receiver's element type, or the argument of `extend_str` is not a string. The text said \"argument\" for both until #1137, so a fixed-array receiver read as a wrong argument."))

# CE2024 ("use of destroyed dynamic array '{name}'") was RETIRED by #1137. It came from
# the typecheck pass, which kept a scope stack of destroyed names and read no flow, and
# every use it reported was reported again by CE2406 from the borrow pass, which reads the
# flow and covers every type. One fault is one code: a use after `.destroy()` is CE2406.

_add(ErrorMessage("CE2026", Severity.ERROR,
    "unterminated interpolation in string literal",
    Category.TYPE, "String interpolation braces must be properly closed with '}'."))

# Struct errors
_add(ErrorMessage("CE2027", Severity.ERROR,
    "struct '{name}' expects {expected} field(s), got {got}",
    Category.TYPE, "Struct constructor must provide exact number of fields."))

_add(ErrorMessage("CE2028", Severity.ERROR,
    "field '{field_name}' expects type '{expected}', got '{got}'",
    Category.TYPE, "Struct constructor field type mismatch."))

# Result type errors
_add(ErrorMessage("CE2030", Severity.ERROR,
    "return statement must use Ok() or Err()",
    Category.TYPE, "Every return in a body that has an error channel spells its constructor: 'return Result.Ok(value)' or 'return Result.Err(e)'. The rule holds for a function, a lambda block body, and an extension or perk-impl method with a '| E' channel alike (#848): nothing wraps a bare value, and a '~' success is 'return Result.Ok(~)'. A BARE body (no '| E') is the other way round (CE2091)."))

_add(ErrorMessage("CE2031", Severity.ERROR,
    "Ok() value type mismatch: expected '{expected}', got '{got}'",
    Category.TYPE, "The value inside Ok() must match the function's return type."))

_add(ErrorMessage("CE2032", Severity.ERROR,
    "blank type (~) can only be used as function return type",
    Category.TYPE, "Blank type cannot be used for variables, parameters, or constants."))

_add(ErrorMessage("CE2039", Severity.ERROR,
    "Err() error type mismatch: expected '{expected}', got '{got}'",
    Category.TYPE, "The error value inside Err() must match the function's error type."))

_add(ErrorMessage("CE2033", Severity.ERROR,
    "foreach needs something to walk, and '{got}' is neither an iterator nor a type with next()",
    Category.TYPE, "Two things are walkable. An ITERATOR, which is what .iter() on an array or a List answers, what .keys() / .values() / .entries() answer on a HashMap, and what a range is. Or any type carrying a method 'next()' that answers Maybe@(T): the loop calls it until it answers None, and that is the whole protocol -- there is no type to implement and no perk to name (HANDLES.md ruling R21). So the fix is one of three: call .iter() on the container, give this type a next(), or check the spelling of the next() it has. Three spellings are refused, each because the loop must be able to call the method repeatedly and read a stop out of its answer: a next() answering a bare T rather than a Maybe@(T) cannot say when to stop; one declaring '| E' answers a Result and not a Maybe; one taking arguments has nothing to be handed; and a 'nom self' receiver answers once and spends the iterator. A fallible iterator puts the failure IN the item instead: Maybe@(Result@(T, E))."))

_add(ErrorMessage("CE2034", Severity.ERROR,
    "foreach item type mismatch: expected '{expected}', got '{got}'",
    Category.TYPE, "The declared item type in foreach does not match the iterator's element type."))

_add(ErrorMessage("CE2035", Severity.ERROR,
    "cannot interpolate expression of type '{type}' into string",
    Category.TYPE, "An interpolation hole takes a value with a string form: an integer, a float, a bool, a string, or a struct, an enum, an array, a `List@(T)` or an `Own@(T)` through the predefined perk `Display`. The compiler derives `Display` from what a type holds -- `Point(x: 1, y: 2)`, `Shape.Circle(5)`, `[1, 2, 3]` -- and `extend T with Display: fn to_str() string` overrides it. A type that holds something with no string form (a function value, a `ptr`, a `HashMap`) has none, and a note names the field or the element. A `HashMap` itself is refused, because its iteration order is not specified. A `Maybe` and a `Result` are not printed: handle the missing value or the error first. Before #1132 a top-level array, `List@(T)` and `Own@(T)` were refused here too, although a type that held one printed it. In a generic body (#1070), a hole of a type parameter needs the constraint `Display` on that parameter: `@(T: Display)`. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE2036", Severity.ERROR,
    "Ok() requires a value. For blank return type use Ok(~)",
    Category.TYPE, "Empty Ok() is not allowed. Use Ok(value) for regular returns or Ok(~) for blank type returns."))

_add(ErrorMessage("CE2037", Severity.ERROR,
    "cannot print Result@(T, E) directly (use .realise() to unwrap first)",
    Category.TYPE, "Result@(T, E) must be explicitly handled before printing. Use .realise(default) to extract the value."))

_add(ErrorMessage("CE2038", Severity.ERROR,
    "empty interpolation in string literal",
    Category.TYPE, "String interpolation braces must contain an expression (e.g., \"{value}\" not \"{}\")."))

# Enum errors
_add(ErrorMessage("CE2040", Severity.ERROR,
    "non-exhaustive match pattern (missing variants: {variants})",
    Category.TYPE, "A match must have an arm for every value of its scrutinee. One checker reads every match (ruling 17 of the tuple design, docs/design/tuples.md): an enum match, a nested enum match and a tuple match. It is the usefulness algorithm over a pattern matrix: an enum position splits into its variants, a tuple position into its elements, and an integer position into intervals of its type, cut at the bounds of the literals and the ranges of the arms. The arms cover an integer position when they cover each interval, so `Maybe.Some(0..=127) -> ...` and `Maybe.Some(-128..=-1) -> ...` cover a `Maybe@(i8)` payload; else a `_` or a binding covers it. A string position has no end of values, so only a `_` or a binding covers it. The `{variants}` slot lists what is missing. For a plain enum match, where no arm tests inside a payload, it lists the names of the missing variants (`Blue, Green`). When an arm tests inside a payload or a tuple, it lists the missing PATTERNS in source syntax: `Maybe.Some(Color.Green)`, `(Color.Red, _)`, `(10, _)`, at most 16 of them. An integer position in a missing pattern is a value or a range of values that no arm matches (`Maybe.Some(128..=255)`). Add an arm for each, or a `_` arm last. An integer or a string scrutinee that the arms do not cover is CE2074. Before ruling 17 the checker compared only the outer variant names, so `Maybe.Some(Color.Red) -> ...` and `Maybe.None -> ...` compiled, and the value `Maybe.Some(Color.Green)` stopped the program at run time with RE2023. That match is this error now."))

_add(ErrorMessage("CE2041", Severity.ERROR,
    "duplicate match arm for variant '{variant}'",
    Category.TYPE, "The same enum variant cannot be matched more than once. An alternative is an arm for this rule: `Color.Red | Color.Red`, and an alternative that names a variant an arm above already matches, are this error at that alternative."))

_add(ErrorMessage("CE2044", Severity.ERROR,
    "wrong number of pattern bindings: variant '{variant}' expects {expected}, got {got}",
    Category.TYPE, "Pattern must bind the exact number of variables for the variant's associated data."))

_add(ErrorMessage("CE2045", Severity.ERROR,
    "enum variant '{variant}' not found in enum '{enum}'",
    Category.TYPE, "The specified variant does not exist in the enum type. Since #542 an enum's dot holds TWO kinds of member -- a variant, and a static method -- so the help names both escapes: add the variant, or declare the name as a static. It is still one namespace: a variant and a static of one name on one enum is CE2103, because the variant would always win."))

_add(ErrorMessage("CE2046", Severity.ERROR,
    "duplicate {word} '{name}'",
    Category.TYPE, "Two enums share the same name in a compilation unit. An `error` declaration is an enum with a flag, and the header calls it an error type."))

_add(ErrorMessage("CE2047", Severity.ERROR,
    "duplicate variant '{name}' in enum '{enum_name}'",
    Category.TYPE, "An enum declares the same variant name more than once."))

_add(ErrorMessage("CE2048", Severity.ERROR,
    "match scrutinee must be an enum, integer or string type, got '{got}'",
    Category.TYPE, "A match dispatches on an enum's variants, on an integer's value with literal arms (#415), or on a string's value with string literal arms. A tuple scrutinee is legal too. Other types have no match semantics. This is the SCRUTINEE's rule and nothing else. It answered four faults over seven emit sites until #741: an arm or a nested pattern that names another enum (CE2107), a nested pattern over a payload that is not an enum (CE2108), and the three `Own(...)` pattern refusals (CE2109). Three of those sites filled the quoted type slot with a whole sentence, so a user read 'got 'Own(...) pattern requires Own@(T) type, got i32''. The slot takes a type and only a type."))

_add(ErrorMessage("CE2049", Severity.ERROR,
    "enum constructor argument type mismatch for variant '{variant}': expected '{expected}', got '{got}'",
    Category.TYPE, "Enum variant constructor argument type does not match the expected associated data type."))

_add(ErrorMessage("CE2050", Severity.ERROR,
    "enum variant '{variant}' expects {expected} argument(s), got {got}",
    Category.TYPE, "Enum variant constructor must provide exact number of arguments for associated data."))

# CE2051 ("{message}", a hashing limitation) was RETIRED by #804. Its one emit site refused
# `.hash()` on an array of arrays. A nested array now has a hash: the hashability gate asks
# the element, the element is an array, and the gate asks its element in turn. The array
# family answers an array's `.hash()` before the derived method is asked. The number is
# not reused.

# CE2052 ("recursive enum '{name}' requires Own@(T) indirection") was RETIRED by the ruling
# on #677 (2026-09-14). The derive pass found an enum cycle in its topological sort and said
# so with a file name and no caret, once per member, and once more for every instance a call
# site solved late, because that sort re-ran per intern. A struct cycle was one CE2095 with
# the chain and the span. One fault class has one code now: the finite-types pass owns every
# inline cycle -- a struct field, a fixed-array element, an enum payload -- and an enum cycle
# reads CE2095 at its first member. The number is not reused.

# List@(T) method errors
# CE2053 ("List@(T).{method}() expects {expected} argument(s), got {got}") was RETIRED by
# #799: a miscount on a List@(T) method or static is CE2009, as on every other callee.

# HashMap@(K, V) type errors
_add(ErrorMessage("CE2054", Severity.ERROR,
    "HashMap@(K, V) key type '{key_type}' does not support hashing (missing .hash() method)",
    Category.TYPE, "HashMap keys must support hashing. Use types that have .hash() method (primitives, strings, structs with hashable fields, enums, arrays). In a generic body (#1070), a key of a type parameter needs the constraint `Hashable` on that parameter."))

_add(ErrorMessage("CE2055", Severity.ERROR,
    "HashMap@(K, V) key type '{key_type}' does not support equality comparison",
    Category.TYPE,
    "HashMap keys must support equality comparison (==). This is required for collision "
    "resolution. The probe compares two keys through the `Eq` contract: an `extend K with "
    "Eq` implementation, else the equality the compiler derives from what the key holds. "
    "A function value, a `ptr` and a `HashMap` have no equality, and neither does a type "
    "that holds one. A `Hashable` override gives a hash only; it does not make a type "
    "comparable (ruling on #936), so a key needs both halves: implement `Eq` beside it. In a generic body (#1070), a key of a type parameter needs the constraint `Eq` on that parameter."))

_add(ErrorMessage("CE2058", Severity.ERROR,
    "HashMap@(K, V) key type '{key_type}' is not comparable (dynamic arrays cannot be HashMap keys)",
    Category.TYPE, "Dynamic arrays are not allowed as HashMap keys due to memory management constraints, at any depth of an array type: `i32[]`, `i32[2][]` and `i32[][2]` (a fixed array of dynamic rows) are all refused. Use fixed-size arrays instead (e.g., i32[3] instead of i32[]); a fixed array of fixed rows (`i32[2][2]`) is a key."))

# Array indexing errors (CE2056)
# CE2057 ("array index {index} out of bounds for array of size {size}") is retired. Only the
# AST index template raised it, as an internal error. A constant index past the end is CE2012
# at compile time, and any other index traps with RE2020 at run time. The number is not
# reused.
_add(ErrorMessage("CE2056", Severity.ERROR,
    "array index {index} is negative (indices must be >= 0)",
    Category.TYPE, "Array indices must be non-negative. Negative indices are not supported. The index is read as CE2012 reads it: a literal (`a[-1]`), a named constant and an expression of them."))

# Generic function call errors (CE2060-CE2069)
_add(ErrorMessage("CE2060", Severity.ERROR,
    "cannot infer type arguments for {kind} '{name}': {reason}",
    Category.TYPE,
    "Type inference failed for a generic call. The text names the kind of the callee: "
    "'generic function' for a generic free function, 'static method' for a static (a "
    "static perk method, an extension static and a built-in static such as `List.new()`; "
    "before #1497 each one was a 'generic function'). A generic FREE function solves its type "
    "parameters from its arguments, and a parameter named only in the return has no "
    "source -- spell the type arguments (`f@(i32)()`). An argument at a parameter that "
    "names no type parameter solves nothing, and the argument check types it at that "
    "parameter: `twice(true, 3)` over `(T x, i64 n)` gives the literal the type `i64` "
    "(#1401). A literal at a type parameter takes no type from its sibling: "
    "`same(big, 1)` over `(T a, T b)` is this error. A generic STATIC solves them in "
    "two steps, as one resolution (#573): from the arguments, for every target type "
    "parameter a parameter names, then from the declared type at the binding site for "
    "the rest. A parameter neither step reaches is this error, and the text names both "
    "sources and the parameter. When the unifier knows why an argument does not fit, "
    "the reason names it: a fixed-size parameter takes an array of that size alone, so "
    "`T[3]` against an `i32[4]` says 'the parameter is 'T[3]', the argument is "
    "'i32[4]'' (#1137). A static method of a perk template on a generic base "
    "(`extend@(T) Box@(T) with Default`, `Box.default()`) follows the same two steps "
    "(#1475). History: from #542 to #573 a static read the stamp "
    "alone, which left a `| E` static unwritable -- a Result-valued call is never "
    "stamped."))

_add(ErrorMessage("CE2061", Severity.ERROR,
    "monomorphized function '{mangled}' not found for '{name}' with type arguments {type_args}",
    Category.INTERNAL, "Internal compiler error: monomorphized function missing from function table."))

_add(ErrorMessage("CE2062", Severity.ERROR,
    "generic '{name}' expects {expected} type argument(s), got {got}",
    Category.TYPE, "A `@(...)` type-argument list does not give the generic the count it "
                   "declares. One rule for every position: an explicit call-site list "
                   "(`id@(i32, i32)(1)`; explicit type arguments are all-or-nothing), a "
                   "written type (`let Box@(i32, i32) b`, a parameter, a field, a payload), "
                   "and an extension or perk-implementation target (`extend@(T, U) Box@(T, U)`). "
                   "Before #796 a written type answered CE2001 'unknown type' and a target "
                   "reached an internal error or was accepted in silence."))

# Radix literal errors (CE2070-CE2079)
_add(ErrorMessage("CE2070", Severity.ERROR,
    "{radix} literal {literal} overflows {type}",
    Category.TYPE, "The literal value is too large to fit in the target integer type. Use a wider integer type or reduce the value."))

_add(ErrorMessage("CE2071", Severity.ERROR,
    "C-style octal literal '{literal}' is not supported. Use '0o' prefix instead (e.g., 0o{octal})",
    Category.TYPE, "Leading zero octals (like 077) are ambiguous and error-prone. Use explicit 0o prefix instead."))

_add(ErrorMessage("CE2072", Severity.ERROR,
    "range expression requires {kind} for start and end bounds. Got {got}, expected {expected}",
    Category.TYPE, "A range bound is an integer, and the range has the type of its bounds (#1301). This code is for a bound that is not a number at all (a string, a bool). A float, and an integer of another type than the range, is CE2121. A range in a match PATTERN (`0x80..=0x8f ->`) takes an integer literal as each bound, and a string bound there (`\"a\"..\"z\" ->`) is this error at that bound: a string has no order that a pattern can read. On a `char` scrutinee the bound is a char literal: the `{kind}` slot reads `char literals` and the `{expected}` slot reads `a char literal`. In every other position the `{kind}` slot reads `integer types`. Added for the pattern position with integer ranges in a match arm."))

_add(ErrorMessage("CE2073", Severity.ERROR,
    "literal {literal} out of range for {type}",
    Category.TYPE, "The literal does not fit the target type's range. Use a wider type, or an explicit 'as' cast if you intend the bit pattern. A literal arm of a match and each bound of a range arm (`0..=255 ->`) take the type of the value they read, by the same rule: on a u8, `-1..=5` and `0..256` are this error at the bound that does not fit."))

# Integer literal match arms (#415)
_add(ErrorMessage("CE2074", Severity.ERROR,
    "non-exhaustive {kind} match: no arm matches {missing} (add a trailing '_' arm)",
    Category.TYPE, "A match must have an arm for every value of its scrutinee. The arms of an integer match cover the type when their literals and ranges together hold every value of it, from the lowest to the highest: `0x00..=0x7f` and `0x80..=0xff` cover a u8, and that match needs no `_` arm. Else the match ends with a `_` arm. The `{missing}` slot names the FIRST value that no arm matches, in decimal and in the base of the first integer arm (`the value 128 (0x80)`), so the gap is visible. The values of a string cannot be listed, so a string match always ends with a `_` arm, and the slot reads `every other string`. The `{kind}` slot names the scrutinee kind: integer or string. Introduced with integer literal match arms (#415), when an integer match also needed a `_` arm in every case; string literal arms use the same code. The cover rule came with integer ranges in a match arm."))

_add(ErrorMessage("CE2075", Severity.ERROR,
    "duplicate literal match arm: value {value} is already matched by arm '{first}'",
    Category.TYPE, "Two literal arms match the same VALUE. For an integer, the radix does not change the value: 0x2a and 42 are the same arm. For a string, the value is read after escape processing: \"\\t\" and a literal tab are the same arm. For a char, the value is its code point: 'é' and '\\u00e9' are the same arm. The `{value}` slot prints a string value with its quotes. The second arm is unreachable. An alternative is an arm for this rule: `\"a\" | \"a\"` in one arm, and `2 | 0x1` after an arm `1`, are this error at the second alternative, in a nested list of alternatives too (`Maybe.Some(1 | 1)`). A non-decimal literal is a bit pattern of the scrutinee type, so on an i8 `0xff` and `-1` are one value and one arm. A RANGE arm (`0x80..=0x8f`) matches each value from its start to its end, and a range or a literal that shares a value with an arm above is this error: the `{value}` slot names the FIRST value in both, in decimal and in the written base (`143 (0x8f)`), and `{first}` names the arm above. One fault gives one diagnostic, so the code depends on what the pattern adds. A literal whose value an arm above matches is this error, because it is a repeated value. A range that shares some values with the arms above and has values of its own is this error. A range whose every value the arms above match adds nothing: it is a dead arm, CE2118, and not this error. Before integer ranges, the literals `0xff` and `-1` on an i8 passed the typecheck and stopped the backend with the internal error CE0000 (a duplicate case value)."))

_add(ErrorMessage("CE2076", Severity.ERROR,
    "match arm does not fit the scrutinee: {arm_kind} arm on a '{scrutinee_type}' scrutinee",
    Category.TYPE, "An integer literal arm (also a byte literal `a'x'`) needs an integer scrutinee, a string literal arm needs a string scrutinee, a char literal arm `'x'` needs a `char` scrutinee, and an enum pattern arm needs an enum scrutinee. A range arm on a `string` scrutinee is this error too; the text names it an integer range or a char range (`'a'..='z'`), by its bounds. One match cannot mix these arm kinds (#415): a string arm on an integer match, an integer arm on a string match, a char arm on a string match, and a literal arm on an enum match are all this error. When the arm holds one character and the other quote form writes the same character, the help gives the arm in that form: a char arm or a byte arm on a `string` scrutinee gives the string arm, a byte arm or a string arm of one character on a `char` scrutinee gives the char arm, and a char arm or a string arm of one ASCII character on an integer scrutinee gives the byte. A literal NESTED in a pattern that reads a value of the wrong kind is CE2119."))

# Compile-time overflow (Ruling 1 of docs/design/compile-time-evaluation.md)
_add(ErrorMessage("CE2077", Severity.ERROR,
    "operator '{op}' gives {value}, which is out of range for {type}",
    Category.TYPE, "An expression whose value the compiler reads is computed at the declared width, and a result that leaves the type is reported. C is the only language that truncates in silence, and truncation made the evaluator disagree with the machine -- a u8 constant of '200 + 100' held 300, so a widening cast read 300 while the program printed 44. The overflow-checked operators are + - * / % and unary minus; & | ^ ~ << >> are width-defined and never report, because the bits that leave the width are lost by design. The escape is a wider type, or an explicit 'as' cast when the bit pattern is what you want. This check is the same in each overflow mode. At run time, a value that the compiler cannot read (two locals) follows the overflow mode: the default 'wrap' loses the bits that leave the type, and '--overflow=trap' stops the program with RE2032 (RE2031 for / and %) (docs/adr/0004-overflow-wrap-default.md)."))

# Named struct constructor errors (CE2080-CE2089)
_add(ErrorMessage("CE2080", Severity.ERROR,
    "unknown field '{field}' for struct '{struct}'",
    Category.TYPE, "Named struct constructor field name does not exist in struct definition."))

_add(ErrorMessage("CE2081", Severity.ERROR,
    "duplicate field '{field}' in struct constructor",
    Category.TYPE, "Field name appears more than once in named struct constructor."))

_add(ErrorMessage("CE2082", Severity.ERROR,
    "missing required field(s) '{fields}' for struct '{struct}'",
    Category.TYPE, "Named struct constructor must provide all required fields."))

_add(ErrorMessage("CE2083", Severity.ERROR,
    "field '{field}' expects type '{expected}', got '{got}'",
    Category.TYPE, "Named struct constructor field type mismatch."))

_add(ErrorMessage("CE2084", Severity.ERROR,
    "'{type_name}' is {kind}, not an error type",
    Category.TYPE, "The `E` of every `Result@(T, E)` is an error type: an enum declared with `error`, or one of the five predefined error types (rule E3, docs/design/error-conversion.md section 2.4). A `Result` is the value of an error channel, and only an error fits into an error channel. The rule covers both spellings, because `T | E` is sugar for `Result@(T, E)`. It covers every position: the channel of a function, a method, a perk contract, a perk implementation, a lambda and a function type, and also a `let`, a field, a payload, a parameter and a generic argument, at any depth. The diagnostic points at the written type that holds the `E`. A type parameter in the `E` position is judged at each instance: the diagnostic is at the instance and names the type argument, and a note points at the template. A `Result` that the compiler infers is not judged, because the position that it comes from was judged. A plain enum, a struct, a primitive, an array, a function type, `Maybe` and `Result` are refused, and the message says which one the type is. For a plain enum, the help says to declare it with `error`. Before E3 the rule was 'the E is an enum' (#663, #668), and CE2086 refused `Maybe` and `Result` by name. A name that spells nothing stops at CE2001."))

_add(ErrorMessage("CE2085", Severity.ERROR,
    "cannot use '| {err_type}' syntax with explicit Result@(T, E) return type",
    Category.TYPE, "When using explicit Result@(T, E) syntax, the error type is already specified. Remove the '| ErrorType' syntax or use implicit return type."))

# CE2086 ("error type cannot be a wrapper: '{type_name}'") was RETIRED by rule E3 of
# docs/design/error-conversion.md (section 2.4). It refused `Maybe` and `Result` by name,
# because CE2084 asked only "is the E an enum". CE2084 now asks "is the E an error type",
# and that question refuses both wrappers.

# CE2087-CE2089 reserved for future extensions
_add(ErrorMessage("CE2090", Severity.ERROR,
    "type-pack element {index} of type '{ty}' does not satisfy constraint '{perk}'",
    Category.TYPE, "Each element type bound to a perk-constrained type-pack '...Ts: Perk' must implement the required perk. In a generic body (#1070), a type parameter or an element of a pack passes the constraint of a pack on only when its own constraints promise it, and the help names the constraint to add."))

_add(ErrorMessage("CE2091", Severity.ERROR,
    "{callable} must use a bare 'return <value>' ('return ~' in a '~' body), not 'return Result.Ok(...)' or 'return Result.Err(...)'",
    Category.TYPE, "A BARE function, lambda, or extension or perk-impl method (no '| E' and no Result@(T, E) return) has an unwrapped ABI: it answers the value itself and no Result, so both Result constructors are refused (docs/design/error-channel.md). A callable with a '| E' channel spells 'return Result.Ok(x)' and 'return Result.Err(e)', and a bare 'return x' there is CE2030. A bare function that can fail writes '| E'. Until #848 a channel body returned its success bare and the compiler wrapped it into Ok in silence (ruling 6 of the UFCS epic, reversed); CE2091 then also refused 'Result.Ok(...)' in a channel body. Until the bare-function change only a method could be bare."))

_add(ErrorMessage("CE2092", Severity.ERROR,
    "function value type mismatch: expected '{expected}', got '{actual}'",
    Category.TYPE, "A first-class function value must match the expected function type exactly: same arity, parameter types, return type, and error type (function types are invariant)."))

_add(ErrorMessage("CE2093", Severity.ERROR,
    "cannot take a function value of '{name}': {reason}",
    Category.TYPE, "A top-level function is a function value. A generic function is a function value only where the position states a function type that solves its type arguments: a typed `let` (`let fn(i32) -> i32 g = identity`), a parameter of a function type, or a typed field. A position that states no function type (a `print` argument, a parameter of an unsolved generic callee), or a function type that does not solve the type arguments, is this error. An extension method, a perk method, an FFI external and a variadic function are not function values (#1105); a variadic function has no function type. A call of a function value can give a value that owns itself and borrows (a lent iterator) to each parameter of an iterator type, and no call can refuse it at a type parameter of the function (CE2449). So a parameter whose written type is a type parameter, in each mode, cannot have an iterator type in the value: a generic `keep@(T)(nom T x)` is no value of the type `fn(nom Iterator@(i32)) -> Box@(Iterator@(i32))`. Write the parameter as `Iterator@(...)`. In a copy of a template the rule applies only to a value that leaves the copy: a value that the copy returns, stores in a field or in a unit variable, gives to a call, binds to a second name or captures. A value that the copy binds to one name and only calls stays: each call there gives it a value of a type parameter, and a type parameter binds no value that owns itself and borrows. The template cannot see the iterator type, so this error comes from the copy."))

_add(ErrorMessage("CE2094", Severity.ERROR,
    "illegal closure capture: {reason}",
    Category.TYPE, "Tier 1 closures capture by value (copy) or by move (owned types). Capturing a borrow (peek/poke) through a closure is deferred to Tier 2. An owning or variadic function-value parameter type is also rejected in Tier 1 (the indirect-call path has no deep-copy/variadic-collapse yet). In a generic body, a parameter whose type owns for every type argument (`|List@(T) y|`) is refused at the template; one that owns only for some type arguments (`|T y|`) is refused at the instance that owns (#1070, R7)."))

_add(ErrorMessage("CE2095", Severity.ERROR,
    "recursive type '{name}' has infinite size: {chain}",
    Category.TYPE, "A type that contains itself by value has no finite size. Every hop in the reported chain stores its target inline -- a struct field, a fixed-size array element, or an enum payload. Break the cycle with indirection: Own@(T) for a single value, or a dynamic array / List@(T) for many. Compare Rust's E0072 and Go's \"invalid recursive type\"."))

_add(ErrorMessage("CE2096", Severity.ERROR,
    "cannot {what} constant '{name}': constants are immutable",
    Category.TYPE, "A constant is emitted as a read-only global (.rodata), so a write that would reach it -- an in-place method, or an indexed assignment -- cannot target one; the store would be undefined behaviour rather than a diagnostic. Copy the constant into a local first and mutate that."))

_add(ErrorMessage("CE2099", Severity.ERROR,
    "invalid size '{size}' for a fixed array: {reason}",
    Category.TYPE, "A fixed array's size is a count of elements, so it must be a positive integer the compiler can read: a literal in any base (256, 0x100, 0b1_0000_0000, 0o400) or the name of an integer constant. One code carries every way it can go wrong, because they share one rule and one fix. The size is read while the unit's AST is built, so the constant must be declared in the SAME unit -- a constant next door is reachable as a value but not as a size (#440). A constant of this unit that is not an integer (a `f64`, a `bool`) cannot count elements, and the reason names its type (#1107). Before this code existed, hex and a name did not parse at all (CE6001, unexpected token) and a zero size left the type unbuilt, which surfaced as CE2007, a missing type annotation on a line that has one (#439)."))

_add(ErrorMessage("CE2098", Severity.ERROR,
    "{kind} target '{target}' mixes concrete type arguments with type parameters",
    Category.TYPE, "An extension target names either every type parameter -- `extend@(T) Box@(T)`, which applies to every instantiation -- or a concrete type for every argument -- `extend Box@(i32)`, which applies to that instantiation alone. A partial form such as `extend@(U) Pair@(i32, U)` is partial specialization, and Sushi has none. Rejecting it is what keeps an ordering rule from ever being needed: two fully-concrete targets cannot overlap and template-versus-concrete is strictly ordered, so `Pair@(i32, U)` against `Pair@(T, string)` -- equally specific, neither more so -- cannot arise. That ambiguity is where Rust's specialization has stalled for years. Name every parameter, make every argument concrete, or implement a perk on the concrete target. A perk implementation's target reads the same rule and the same code (#860)."))

_add(ErrorMessage("CE2100", Severity.ERROR,
    "'{method}' needs an element type with equality: {reason}",
    Category.TYPE, "contains() and index_of() compare the needle against each element with '==', and starts_with() and eq_range() compare two arrays element by element with '=='. The element type must be one that '==' accepts (CE2514 is the operator half of the same rule): a numeric type, bool, string, or a struct or an enum with a derived or implemented `Eq`. A closure element, or a struct that holds one, has no '==', so a search over it has no meaning the compiler could supply. Implement `Eq` for the element (`extend T with Eq: fn eq(T other) bool`), or search an array of the identifying part instead. An array element (fixed or dynamic, at any depth) is refused too, because an array has no '==' at the top level (CE2514). An array has no derived `Eq`. A struct that holds the row (`struct Row: i32[2] cells`) takes a derived `Eq` that compares the row element by element, and a `Row[]` can be searched (#1116). In a generic body (#1070), a search in an array or a List of a type parameter needs the constraint `Eq` on that parameter."))

_add(ErrorMessage("CE2101", Severity.ERROR,
    "invalid element '{element}' in an array extension target",
    Category.TYPE, "An array extension target's element position takes exactly two spellings: a bare undeclared name, which binds a type parameter (`extend@(T) T[]` applies to every element type), and the name of a plain declared type (`extend i32[]`, `extend Crate[]`), which applies to that array type alone. A generic instantiation (`extend Maybe@(T)[]`) has no meaning here -- the parameter would bind through two layers. A nested array element (`extend T[][]`, `extend i32[][]`, `extend i32[3][]`) is refused for the same reason, and it is not necessary: `extend@(T) T[]` binds `T = i32[]` and applies to an `i32[][]` receiver, and to an `i32[3][]` one with `T = i32[3]`. Before this code, the generic-element spelling fell through to the concrete path and reported a false CE2001 for a type nobody had to declare."))

_add(ErrorMessage("CE2097", Severity.ERROR,
    "method '{name}()' collides with the built-in '{type}.{name}()'",
    Category.TYPE, "Method resolution always considers built-in methods before extension methods -- during type validation, during type inference, and again during code generation -- so an extension method whose name collides with one is compiled and then never called. The built-in families are: the hash() and clone() the compiler derives for every struct and enum; the primitive and string methods (to_str, hash, to_bits, len, trim, ...); the array methods; and the methods of the built-in containers Result, Maybe, Own, List and HashMap. A perk implementation is the supported way to replace a built-in that yields to a perk (the derived hash() and clone(), the contract methods eq, compare and to_str, and the primitive methods): it takes precedence at every layer, by design. A built-in of the string, array and container families answers before a perk too, so a perk method of its name (written, or a default body that the implementation does not write) is this error (#1504): before this rule, `extend string with P: fn len() i64` failed at the stdlib link with an internal error. A default body is reported at the perk of the implementation, with a note at the default. A generic-target template (`extend@(T) T[]`, `extend@(T) List@(T) with P`) is judged where it is written, on its target over its type parameters: a name that the family defines for every type argument (`len`, `push`, `get`, `hash`, ...) is refused at the template, with no instance, call or copy needed. Before this rule, the template compiled with no diagnostic and every call ran the built-in. A CE2097 on a perk method stops the analysis after the `shadowing` pass (as CE2095 does), because a call through a constraint would reach the refused method; the other faults of the program show after the rename. A static perk method that has the name of a built-in static of its type (`f64.from_bits`, `f32.from_bits`, `string.from_bytes`, `char.from_u32`, `List.new`) is this error too (#1475), and so is an extension static of that name (`extend f64 static from_bits(u64 bits) f64`, #1489): the built-in static is always chosen first, so the user static could never be called. A public method that a stdlib module declares on a built-in type (`string.upper`, `T[].map`) is visible in every unit, so an extension of its name is this error too, with a note at the stdlib declaration. The only repair there is another name: a perk method of that name is CE4007."))

_add(ErrorMessage("CE2063", Severity.ERROR,
    "cannot infer method type parameter{plural} {names} for '{method}' from this call",
    Category.TYPE, "A method-level type parameter (`extend@(T) List@(T) mapv@(U)(...)`) is inference-only in v1: there is no call-site `@(...)` slot on a method call, so every parameter must be solvable from the arguments. Two shapes cannot be solved, and the help names the one that applies. The bare-param lambda: `xs.mapv(|x| x * 2)` gives the lambda no type of its own, so nothing unifies against `fn(T) -> U`; the escape is to annotate the lambda's parameter -- `xs.mapv(|i32 x| x * 2)` -- or to pass a named function. And a type parameter that no parameter type holds: no argument can solve it, so the help says to write it in a parameter type. A written parameter type is resolved before the solve, so `|P p|` over a struct or an enum `P` solves as `|i32 x|` does (#1135); the help blamed the lambda for that case before."))

_add(ErrorMessage("CE2064", Severity.ERROR,
    "method type parameter '{name}' shadows a type parameter of the extension target",
    Category.TYPE, "The receiver target's bare names (`extend@(T) Box@(T)`, `extend@(T) T[]`) and the method's own `@(...)` list share one namespace inside the body, so a repeated name would make `T` mean two types in one signature. Rename the method-level parameter. The rule mirrors CE2097's spirit: a declaration that could only ever mislead is refused where it is written."))

_add(ErrorMessage("CE2065", Severity.ERROR,
    "cannot infer the type of '{constructor}': {reason}",
    Category.TYPE, "A generic struct constructor in a position with no declared type solves its type parameters from its arguments, as a generic function call does (#1150): `Box(5)` is `Box@(i32)`. Each argument is unified with the field it fills, through the one leading solver. Two arguments that give one type parameter two types cannot be solved: `Both(1, \"x\")` over `T left` and `T right` gives `T` the types `i32` and `string`, and the reason names the field and the argument that disagree. A literal takes no type from its sibling here, the rule of a generic call (`same(big, 1)` is CE2060). Declare the type first, `let Both@(i64) b = Both(big, 1)`: a declared type gives the type arguments and each argument is then checked against its field. A constructor whose arguments give a type parameter nothing is CE2112. Until #1150 every generic struct constructor with no declared type was CE2008 'undefined function', which is false: the name is a declared type."))

_add(ErrorMessage("CE2102", Severity.ERROR,
    "'{type}' has no static method '{method}'",
    Category.TYPE, "A name behind a type's dot is a MEMBER of that type (#542, ruling Q1): a variant, or a static method. This type declares neither of that name. Before statics existed the struct spelling answered CE1001 'use of undeclared identifier' for a type that IS declared -- wrong about the one thing it named, because the fault is the POSITION and not the name. Declare the method as `extend {type} static {method}(...)`, or call an instance method on a value of the type. When a perk of a source stdlib module that the unit does not import declares the static and the module implements the perk for the type (`i32.default()` with no `use <default>`), the help names the import (#1517). For a type that the module does not implement the perk for, the import does not fix the call, so the help says how to declare the static (#1562). When the implementation has a constraint that a type argument does not meet, the help names the import and what is missing: `List@(Q)` also needs `Q` to implement `FromJson` (#1583). On a type parameter (`T.make()`, #1475) the type has the statics that its constraints promise, the superperks included, and nothing more: a note points at the declaration of the parameter, and the help names the perks that declare `static fn make`. Add one of them to the constraints. Before #1475, `T.make()` was CE1001 at `T`."))

_add(ErrorMessage("CE2103", Severity.ERROR,
    "static method '{method}' collides with a variant of enum '{enum}'",
    Category.TYPE, "One namespace sits behind a type's dot (#542, ruling Q1): a name there is a variant or a static method, never both. A variant always wins at the call site, so a static of that name is compiled and then never called -- the hazard CE2097 refuses for a built-in. Relational: the primary sits at the static declaration and a note at the variant. Rename the static. A static perk method on an enum follows the same rule (#1475)."))

_add(ErrorMessage("CE2104", Severity.ERROR,
    "a static method cannot be declared on an array or an iterator target",
    Category.TYPE, "A static is called on the TYPE name, and an array type has no spelling in an expression position: `i32[].two()` is a parse error, and there is no form that would reach `extend i32[] static two()` or `extend@(T) T[] static two()`. An iterator has a spelling, but `Iterator.name()` reaches only the built-in statics of the iterator (`Iterator.new`), so no form reaches `extend@(T) Iterator@(T) static two()` or `extend Iterator@(i64) static two()` (docs/design/iteration.md, ruling 13). The declaration would compile and never be callable, which is the hazard CE2097 refuses for a colliding built-in -- if the situation cannot possibly do what the user wrote, it is an error and not a warning. Write a free function, or a static on a struct that holds the array or the iterator."))

_add(ErrorMessage("CE2105", Severity.ERROR,
    "'{name}' is a type, not a value",
    Category.TYPE, "A type name is written in a TYPE position -- a declaration, an annotation, a constraint -- and behind its own dot, where it names a member (#542, ruling Q1). It is not a value, so a value position cannot hold it. An enum name used to pass every semantic pass and reach the emitter, where it answered CE0055 'unknown variable or constant' with the note that says the fault is a compiler bug: no file, no line, no caret, and the blame on the wrong person (#600). A struct name answered CE1001 'use of undeclared identifier' about a type that IS declared, which is the answer CE2102 already retired for the receiver position: the fault is the POSITION and not the name. One ladder answers both now (`semantics/name_ladder.py`). Write a value of the type: a variant for an enum, a construction or a static for a struct. A type parameter of the body in progress is a type name too (#1475): `T` in a value position is this error (before #1475, CE1001), and `T.default()` is a static call. `Self` before a dot in a perk implementation is the target: a member read (`Self.x`) on a target that is no enum is this error, as `Point.x` is."))

_add(ErrorMessage("CE2106", Severity.ERROR,
    "'{type}' has no field '{field}'",
    Category.TYPE, "A name behind a VALUE's dot is a field of that value's type, and this type declares no such field -- CE2102 is the same rule one position over, behind a TYPE's dot. The typecheck pass used to let an unknown field through untouched: the read reached codegen, and the backend was the first thing to notice, answering CE0029 with the note that says the fault is a bug in the compiler -- tier 1, no file, no line, no caret, and the blame on the wrong person for what is a typo (#630). The four backend CE0029 sites stay as the internal backstop they read as. A METHOD is not a field: `v.name` with no parentheses reads a field, and a bound-method value is deferred to Tier 2, so write the call. #630 answered only a STRUCT receiver. A receiver that carries NO field -- an array, a primitive, a string, a closure, a `ptr` -- still reached the backend, where the SHAPE of the read picked the internal code: CE0031 off a name or an assignment target, CE0044 through a field, CE0043 through an array element (#661). One rule answers them all, and `builtin_method_exists` is what tells a compiler-defined method from a typo, so `s.len` reads the same note a struct's method read does. An ENUM receiver reads it too (#666). #661 left that one alone, and it was worse than an internal error: a `Maybe@(T)` is an ordinary interned enum, so the backend unwrapped the receiver to its payload struct and read field 0, which is the TAG -- `pts.get(0).x` compiled clean and printed 0 where the element held 11, and a test fixture had frozen the wrong number. An enum carries variants, and a variant is reached by a pattern and not by a dot, so the help says to take the value first: `??`, `.realise(default)` or `match` for a Result, `.realise(default)`, `match` or `.or_err(nom e)??` for a Maybe (`??` takes a Result only), `match` for a user enum. A `Maybe@(T)` gets no implicit unwrap, for the reason a condition is a bool and nothing else (#522/#532), and because the `None` arm has no answer. A type parameter has no field (#1070): a constraint promises methods and nothing else, so a generic body cannot read a field of a value of a type parameter. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE2110", Severity.ERROR,
    "a {kind} cannot be an extension or perk-implementation target: '{target}'",
    Category.TYPE, "An extension names a type that the extension table can key on: a primitive, an array, a struct or an enum. A function type and a tuple type are structural, and an extension on one is not designed. A tuple is refused by ruling 5 of the tuple design (docs/design/tuples.md): write a struct with named fields and extend that, or a free function that takes the tuple. For a function type, the table key, the symbol, a perk implementation on it and a closure as `self` all have no rule. The declaration was accepted and then dropped in silence until #771, so a call answered CE2008 'undefined function' and a `self` in the body answered CE2008 'undefined function 'self''. It is refused at the target now, and it is the one diagnostic: the body is not checked and a call of the method adds nothing. A perk implementation follows the same rule (#864): `extend fn(i32) -> i32 with P` compiled, and a call of the perk method on a function value ran. A method a function value carries is built in (`.clone()`). Write a free function that takes the function value as a parameter."))

# The three match-pattern refusals CE2048 used to answer (#741). CE2048 stays the
# SCRUTINEE's rule, and these three are the PATTERN's.
_add(ErrorMessage("CE2107", Severity.ERROR,
    "pattern matches enum '{got}', but the value has type '{expected}'",
    Category.TYPE, "A pattern names the enum it destructures, and the value it reads is of another type. This is the outer arm's rule and the nested pattern's rule alike: `Other.Alpha ->` against a `Shape` scrutinee, and `Outer.Wrap(Other.Alpha)` against a payload the variant declares as `Inner`. It is relational, so the note points at the value -- the scrutinee for an outer arm, the variant that declares the payload for a nested one. Both sites answered CE2048 until #741, which reads 'match scrutinee must be an enum or integer type, got 'Other''. That sentence was false twice over: 'Other' IS an enum, and the enum the slot named was the PATTERN's and not the scrutinee's."))

_add(ErrorMessage("CE2108", Severity.ERROR,
    "nested pattern needs an enum value, got '{got}'",
    Category.TYPE, "A nested pattern destructures a variant's payload, so the payload must be an enum. `Box.Held(Other.Alpha)` over a `Held(i32)` reads this, and so does the same shape one level down inside an `Own(...)` pattern -- one rule, two positions. An element of a tuple pattern is a third position: `(Color.Red, n)` over a `(bool, i32)` reads this too. Both answered CE2048 until #741, where the Own position put a whole sentence in the quoted type slot: 'got 'Nested pattern inside Own(...) requires enum type, got i32''."))

_add(ErrorMessage("CE2109", Severity.ERROR,
    "Own(...) pattern needs an Own@(T) value, got '{got}'",
    Category.TYPE, "An `Own(...)` pattern reads through an owning pointer, so the value it reads must be an `Own@(T)`. A plain payload is not one, and neither is a malformed `Own@(i32, i32)`, whose payload cannot be read -- that one arrives behind a CE2001 for the type itself. It answered CE2048 until #741, which put the whole explanation inside the quoted type slot: 'got 'Own(...) pattern requires Own@(T) type, got i32''."))

_add(ErrorMessage("CE2111", Severity.ERROR,
    "cannot infer the element type of an empty {form}",
    Category.TYPE, "An empty `from([])`, a `new()` or a bare `[]` spells no element, so it takes the element type of its POSITION: a `let`, a field, a payload, a parameter, a `.realise()` default, a return (#544). A position with no type -- a method receiver, an index base, a `println` argument -- gives it nothing, and no element can be read. It reached the backend with no stamp, and the backend answered the internal error CE0042 with the note that says the fault is in the compiler (#868); `new()` did the same until #889, and a bare `[]` was the internal error CE0000 until #1345. A bare `[]` takes a `T[]` position only: a fixed array holds at least one element, so a `T[N]` position refuses it with CE2011. Declare the array first: `let i32[] xs = from([])`, then use `xs`."))

_add(ErrorMessage("CE2113", Severity.ERROR,
    "a string is immutable: `s[i]` reads a character and cannot be written",
    Category.TYPE, "A string gives its characters in place for a read: `s[i]` answers the `char` at character index `i`, bounds-checked like an array index (RE2020), and `s.as_bytes()[i]` answers the `u8` at byte offset `i` (#1091). A write through either is refused. A string bound from a literal lives in `.rodata`, so a store there is undefined behaviour, and a string is immutable by design in every other position too. Build a new string instead: copy the bytes with `s.to_bytes()`, change the `u8[]`, and hand it over with `string.from_bytes(nom b)`, which checks that the bytes are UTF-8 and takes the buffer with no second copy (it answers `string | Utf8Error`)."))

_add(ErrorMessage("CE2114", Severity.ERROR,
    "a value of type {type} is not indexable: only an array or a string takes `[i]`",
    Category.TYPE, "An index reads an element of an array (`T[N]`, `T[]`) or a `char` of a string, and nothing else. A `List@(T)` answers `.get(i)` (a `Maybe@(T)`), a `HashMap@(K, V)` answers `.get(key)`. Before #1091 this was CE2002 with the text of an assignment, `cannot assign string to array type`, which described a mismatch that the program did not write."))

_add(ErrorMessage("CE2112", Severity.ERROR,
    "cannot infer the type of '{constructor}': nothing gives {params}",
    Category.TYPE, "A generic enum constructor takes its instance from the position that holds it: a `let`, a `return`, a parameter, a field, a payload. A position with no declared type -- a match scrutinee, a method receiver, a `??` operand, a foreach iterable, an interpolation hole, an expression statement, a generic argument -- gives it nothing, so the arguments give the type: `Maybe.Some(1)` is `Maybe@(i32)` and `Slot.Full(7)` is `Slot@(i32)`. A type parameter that no argument gives has no source: the error type of `Result.Ok(1)`, the Ok type of `Result.Err(e)`, the type of `Maybe.None()`. There is no default, and a missing error type is not `StdError` (the rule of Rust E0282 and of Swift). Declare the type first, `let Maybe@(i32) m = Maybe.None()`, then use `m`. Until #1005 the typecheck pass accepted such a constructor with no stamp, and the backend stopped with an internal error (CE0113, CE0055, CE0124 or CE0015). A generic STRUCT constructor follows the same rule from its fields (#1150): `Box(5)` is `Box@(i32)`, and a type parameter that no field argument gives is this error (`struct Marker@(T)` with only an `i32` field). Two arguments that disagree are CE2065. Until #1150 such a constructor was CE2008 'undefined function'."))

_add(ErrorMessage("CE2115", Severity.ERROR,
    "cannot print a value of type '{type}'",
    Category.TYPE, "`print` and `println` take what an interpolation hole takes (CE2035): an integer, a float, a bool, a string, or a struct or an enum through the predefined perk `Display`. An array, a `List@(T)` and an `Own@(T)` print as a type that holds them prints them (`[1, 2, 3]`, the payload of an `Own@(T)`), and a `HashMap` is refused, because its iteration order is not specified. A `Maybe` must be handled first -- `match` it, or take the value with `.realise(default)`. A type that holds something with no string form has none, and a note names the field or the element. Before this code the typecheck pass asked nothing but CE2037, and such a value reached the backend and became the internal error CE0017. In a generic body (#1070), a print of a type parameter needs the constraint `Display` on that parameter: `@(T: Display)`. An element of a pack, which an 'expand' binds, is a type parameter for this rule: it has what the constraints of the pack promise, and nothing more (#1070, R6)."))

_add(ErrorMessage("CE2116", Severity.ERROR,
    "the message of an assert must be a string, got {got}",
    Category.TYPE, "`assert(cond, message)` prints its message when the condition is false, so the message is a `string`: a literal, an interpolation, or a call that answers one. An assert does not convert a value to a string for you, as `print` does, because the message is a sentence about the fault and not a value to show. Write the value in an interpolation hole: `assert(n > 0, \"n was {n}\")`. The program builds the message only when the condition is false (docs/design/assert.md)."))

_add(ErrorMessage("CE2117", Severity.ERROR,
    "cannot destructure '{type}': it is not a tuple",
    Category.TYPE, "Only a tuple destructures: `let (a, b) = t` splits a tuple value into its elements, and each binder owns its element (from an owned value) or borrows it (from a borrow). A struct has named fields and reads them by name (`s.field`); a struct field that owns a resource comes out with a marked field take (`nom s.field`). A nested destructure element follows the same rule: the element it splits must be a tuple. The item of a `foreach` destructure and the right side of a destructuring rebind (`(a, b) := v`) must be a tuple too. A tuple pattern in a `match` arm reads a tuple, at the top of an arm, in an enum payload and in another tuple pattern, so it is refused over a value of any other type. Added with tuples (docs/design/tuples.md)."))

_add(ErrorMessage("CE2118", Severity.ERROR,
    "unreachable match arm '{pattern}': the arms above it match every value it matches",
    Category.TYPE, "Ruling 18 of the tuple design (docs/design/tuples.md). A match tries its arms in order, and an arm runs only for a value that no arm above it matches. When the arms above match every value that this arm matches, the arm can never run: `(_, _) -> ...` before `(Color.Red, _) -> ...`, or `Maybe.Some(c) -> ...` before `Maybe.Some(Color.Red) -> ...`. Such an arm is dead code, and dead code is an error in Sushi, as a statement after a `return` is. The note at each covering arm names the arms that match those values first; the arms together can cover it, as `(Color.Red, _)` and `(Color.Green, _)` cover `(_, Color.Red)`. Remove the arm, or move it above the arms that cover it. One checker reads every match (ruling 17): an enum match, a nested enum match, an integer match and a tuple match. The arms of an integer match can cover the type (CE2074), so a `_` arm after arms that hold every value of a u8 is this error. A range arm whose every value the arms above match is this error, and so is a range that matches no value (`5..5`). Where an older rule names the fault, that rule is the one diagnostic for the arm: a second arm for the same enum variant is CE2041, a `_` arm that is not the last arm is CE2041 (and the arms after it get no second error), and a literal arm for a value that an arm above matches is CE2075, as is a range that shares some values with the arms above and has values of its own. An alternative of an arm (`Maybe.Some(1) | Maybe.None -> ...`) takes the same rule, with the error at that alternative: it can never match when the arms above and the earlier alternatives of the same list match every value it matches, as `2` after `_` in `1 | _ | 2`. When every alternative of an arm is dead, the error is once for the whole arm. Before ruling 17 the checker compared only the outer variant names, so an arm that could not run was accepted in silence."))

_add(ErrorMessage("CE2119", Severity.ERROR,
    "{kind} literal pattern needs {kind} value, got '{got}'",
    Category.TYPE, "An integer literal and a string literal are legal in every pattern position (decision D3 of the tuple design, docs/design/tuples.md): a literal arm of a match, an element of a tuple pattern (`(0, n) ->`, `(\"get\", v) ->`) and a payload of an enum pattern (`Maybe.Some(0) ->`, `Maybe.Some(\"--help\") ->`). Inside a pattern, the value at the position must then be of the literal's kind: an integer for an integer literal, a `string` for a string literal. The `{kind}` slot names the literal kind with its article (`an integer`, `a string`), so that the text reads correctly for both kinds. A `bool`, a float and a struct have no literal pattern: such a position takes a binding or `_`, and the arm body tests the value (`(b, n) -> if (b): ...`). A literal arm at the top of a match whose scrutinee is of another kind is CE2076. Added with tuple patterns; the string kind was added with string literal arms."))

_add(ErrorMessage("CE2120", Severity.ERROR,
    "the destructure names {count} elements, but '{type}' has {arity}",
    Category.TYPE, "A `let` destructure names one element for each element of the tuple, in order: `let (q, r) = n.divmod(2)` splits a two-element tuple. A `_` is an element too, so it keeps the count. A nested destructure follows the same rule for the nested tuple. There is no rest element: write `_` for each element the destructure does not keep. A `foreach` destructure (`foreach((k, v) in pairs.iter()):`) and a destructuring rebind (`(a, b) := f()`) are destructures too, and they take the same rule. A tuple pattern in a `match` arm (`(a, b, c) ->`) names one item for each element by the same rule. Added with tuples (docs/design/tuples.md)."))

_add(ErrorMessage("CE2122", Severity.ERROR,
    "a range is a value only where an `Iterator@(T)` of an integer `T` is expected, and a slice only in the index of an array or a string",
    Category.TYPE, "A range (`a..b`, `a..=b`) has four positions. It is the iterable of a `foreach` (`foreach(i in 0..3):`), which walks it directly. It is an element of an array literal (`[0..3]`, `from([0..n])`), where it is a run of elements. It is the index of an array or a string (`data[1..3]`), where it is a SLICE: a borrowed `T[]` view of a part of a `T[]`, a `T[N]` or a `List@(T)`, or a borrowed `string` view of a part of a string (#1226, docs/design/slices.md). A reversed range (`data[(0..3).rev()]`) has no slice, so a range in that index position is this error. And it is a VALUE, an owned `Iterator@(T)`, in every position where an `Iterator@(T)` of an integer `T` is expected, written or propagated: a `let` of that type, an argument, a `return`, a constructor field, an enum payload and a container element (#1259). In every other position a range is this error: an `i32` position, an operand, a `let` of another type, and a generic `T` that nothing else solves (`f(nom 0..3)` over `fn f@(T)(nom T x)`). Walk it with `foreach`, spell it into an array with `from([a..b])`, or give it to a position of the type `Iterator@(T)`. The item type of a range is the type of its bounds (docs/adr/0001-index-width-i64.md), and a value position gives `T` to its literal bounds: `let Iterator@(i64) r = 0..5` is an i64 range. `.rev()` is the one method a range takes, and the result is a range again, with the same positions: `foreach(i in (0..3).rev()):`, `[(0..3).rev()]` and `let Iterator@(i32) d = (0..3).rev()`. Any other method on a range is this error. Until #1226 an index position took no range, and `data[1..3]` was this error. Until #1165 a range given to a generic function passed the typecheck pass and stopped the backend with the internal error CE0000. Until #1259 a range was a value in no position. Until the string view, a range in the index of a string was this error too."))

_add(ErrorMessage("CE2121", Severity.ERROR,
    "{position} is {expected}, got {got}",
    Category.TYPE, "An index position takes a value of any integer type, of any width and any sign (docs/adr/0001-index-width-i64.md, the Go rule): an array index `a[i]`, a string index `s[i]`, a slice bound `a[i..j]` and a repeat count `[v; n]`. A bare literal takes i64 there. A value of another type (a float, a bool, a string) is refused, and the help gives `as i64` for a float. The value is widened to i64, and the bounds check compares it with the length at 64 bits, so a negative index and an index above 2^32 both stop the program (RE2020). A range has the type of its bounds: a literal bound takes the type of the other bound, two literal bounds take i32, and a value position (`Iterator@(T)`) gives `T` to both. A typed bound of another type than the range is this error too, with the help `as T` and a note at the bound that gave the type: `a..b` with an i64 `a` and a u8 `b`. A bound of an array literal run (`[a..b]`) is still i32. Until #1301 every range bound was i32. The text names the position and states the rule, because nothing is assigned. A method argument in an index position (`get`, `insert`, `truncate`, `s`) is CE2006, which names the argument; an assignment of the wrong type is CE2002. Until #1137 this fault was CE2002, whose text said 'cannot assign'. Until the ADR every index position took i32 alone (#870)."))

_add(ErrorMessage("CE2123", Severity.ERROR,
    "a string pattern cannot hold an interpolation hole",
    Category.TYPE, "A match arm compares the value with a FIXED value, and the compiler must know that value. A hole (`\"{x}\" ->`) is a run-time value, so a double-quoted pattern with a hole is refused. The compiler does not read the hole as a value to compare with, and it does not fold it. The escapes `\\{` and `\\}` are literal braces: write `\"\\{x\\}\" ->` to match the braces as text. To compare with a run-time value, use a `_` arm and test the value in the arm body (`_ -> if (s == x): ...`), or bind it in a nested position. Added with string arms in a match."))

_add(ErrorMessage("CE2124", Severity.ERROR,
    "the extension declares '{name}' as a type parameter of the target '{target}', and '{name}' is a type",
    Category.TYPE, "An extension declares the type parameters of its target in the `extend@(...)` list (#1442), with their bounds: `extend@(T: Clone) List@(T) filter(...)`, `extend@(T: Clone) T[] filter(...)`, `extend@(T: Eq) Box@(T) with Show:`. A name that a unit declares is a type, and a target argument that names a type is a constraint on one instance (`extend Box@(Point)`). A declared type parameter that names a type would give one name two meanings in one declaration, so it is refused, with a bound or without one. Rename the parameter so that it names no type, or remove it from the list to constrain the target to the instance. Before #1442 a bound stood in the target itself (`extend Box@(Point: Clone)`), and only a bound on a type was refused. The declaration is refused, and a call of its method gives no second error."))

_add(ErrorMessage("CE2125", Severity.ERROR,
    "range '{range}' goes down: a range always goes up",
    Category.TYPE, "A range always goes up: `a..b` yields a, a+1, ..., b-1 and is empty when a >= b; `a..=b` yields a to b and is empty when a > b. A countdown is written `(a..b).rev()`, which yields the same values, last first: `(1..=10).rev()` is 10 down to 1, and `(0..n).rev()` is n-1 down to 0 and empty when n is 0. This error is for a range whose two bounds the compiler can read and whose start is above its end, in a `foreach` iterable, in an array literal element (a constant and a fixed array included) and in a slice (`data[3..1]`), with or without `.rev()`. A slice whose computed bounds go down stops the program with RE2028, because a slice is not empty when its bounds are out of order. The help gives the countdown that yields the values the bounds name: `10..0` is `(1..=10).rev()`, `10..=0` is `(0..=10).rev()`. A range with a computed bound gets no diagnostic: it is empty when it does not go up. Before this rule the values gave the direction, so '10..0' counted down. That made the empty case run backward when a bound was computed: the countdown `(n - 1)..=0` visited -1 and 0 when n was 0, where it must visit nothing. An inclusive range could never be empty. The countdown is `(0..n).rev()` now, and it is empty when n is 0. Rust, Kotlin and Python write the direction in the code, never in the data, and Sushi does the same. `3..3` in a `foreach` is legal and empty; in an array literal it is CE2019, because it spells no slot. A range in a match PATTERN (`0x80..=0x8f ->`) goes up by the same rule, and `0x8f..=0x80` or `5..3` there is this error. Its help gives the written order to use (`0x80..=0x8f`), because a pattern has no direction to keep. The bounds are read as values of the scrutinee type, so on an i8 `0x80..=0xff` is -128 to -1 and goes up. `5..5` in a pattern goes nowhere: it matches no value, which is the dead-arm error CE2118."))

_add(ErrorMessage("CE2126", Severity.ERROR,
    "alternative '{alternative}' binds differently from the first alternative: {detail}",
    Category.TYPE, "The alternatives of a pattern (`Shape.Circle(r) | Shape.Ring(r) -> ...`) bind the same names, with the same types and the same modes (bare, `peek`, `poke`, `nom`), as in Rust and Python. The arm body reads one binding, whatever alternative matched, so a name that only one alternative binds has no value on the other path, a name with two types has no one type, and a name with two modes is a copy on one path and a reference or a take on the other. The `{detail}` slot names the first difference: a name that is not bound, a name the first alternative does not bind, a different type, or a different mode. The note is at the first alternative, which every other alternative is held to. A nested list of alternatives (`Maybe.Some(Shape.Circle(r) | Shape.Ring(r))`) takes the same rule. Write two arms when the alternatives must bind different things. Added with `|` alternatives in a match pattern."))

# CE2127 ("the iterator of HashMap '.{method}()' must be the iterable of a foreach") was
# RETIRED by #1259. The loop found the bucket layout only from the receiver of the call, so a
# HashMap iterator was legal only as the iterable of a `foreach`. An iterator is a value now,
# and it carries its own `next_fn`, which knows the bucket layout. A borrowed HashMap
# iterator in a position that takes it is CE2411, as every other borrowed iterator is.

_add(ErrorMessage("CE2129", Severity.ERROR,
    "'{method}' cannot keep the borrowed items of '{type}'",
    Category.TYPE, "`collect` and `partition` keep each item in a `List@(T)`. An item of `Iterator@(peek T)` is a BORROW of a value that the source keeps, and there is no `List@(peek T)`: a list of borrows has no owner for its elements (CE2419). The compiler inserts no deep copy, so `collect` and `partition` over a `peek` item of an owning type (a `string`, a `List`, a struct that holds one) are this error, and so is an item whose tuple element is a `peek` of an owning type (`Iterator@((i32, peek string))`). Clone each item first: `.clone_each().collect()` gives `Iterator@(T)`, owned items, one `.clone()` for each. Over a plain item (an `i32`, a struct of numbers) the two modes are one type, and `collect` is legal. In a generic body a type parameter may own (#1070), so `collect` over `Iterator@(peek T)` is this error where the template is written; write `.clone_each()` with `T: Clone`. `flat_map` gives owned items too: it drops each inner iterator when it ends, and an item can live after that, so a function that answers an iterator with a `peek` item of an owning type (`words(n).iter()` over a `string[]`) is this error; write `.clone_each()` at the end of the function. Added with the iterator adapters (#1228)."))

_add(ErrorMessage("CE2130", Severity.ERROR,
    "the left side of ':=' is not a place",
    Category.TYPE, "The target of a rebind (`x := v`), and each target of a tuple rebind (`(a, b) := v`) that is not a new binder, is a PLACE: a local, a unit-level `var`, a C global, or a field or an element of a place (`p.x`, `a[0]`, `t.0`, `a[i].x`). A rebind writes a value into the storage of its target, and any other expression has no storage to write: a literal, the result of a function call or of a method call (`a.len()`, `m.realise(0)`, `o.get()`), the value of an operator (`y + 1`) and a slice. A slice (`a[0..1]`) is a borrowed view of its array, not a place of its own: write each element (`a[0] := v`), or rebind the whole array (`a := b`). A field of a temporary (`h().x := 3`) is a place, and the borrow pass refuses its write with CE2429. The caret is at the target. Before this code, such a target was an internal error (CE0000) of the typecheck pass (#1284)."))

_add(ErrorMessage("CE2128", Severity.ERROR,
    "'{method}' needs a numeric element type, and '{element}' is not numeric",
    Category.TYPE, "The array reductions `.min()`, `.max()` and `.add_up()` read each element as a number: `.min()` and `.max()` compare with the `<` of a number, and `.add_up()` adds with the `+` of a number. The element type must be an integer type or a float type. A `bool`, a `string`, a struct, an enum, an array and a function value are refused, on a fixed and on a dynamic array alike. For an order over other element types, sort the array with `.sort()` from `<collections/sort>`, or reduce it with `.fold()` from `<collections/iter>`. The reduction that adds is named `add_up` and not `sum`, so a user extension named `sum` or `total` on an array does not collide with a built-in (CE2097)."))

_add(ErrorMessage("CE2131", Severity.ERROR,
    "the step of 'step_by' is {step}, and a step must be 1 or more",
    Category.TYPE, "`it.step_by(n)` gives the first item of `it`, and then each n-th item. A step below one gives no next item, so a step that the compiler can read and that is 0 or less is this error. The step is read through the constant evaluator: a literal, a named constant and an expression of them. A step that the compiler cannot read (a local, a parameter, the answer of a call) is not an error: below one it takes a step of 1, and the program does not stop. The step is an index position, so it takes any integer type (docs/adr/0001-index-width-i64.md). `take(n)` and `skip(n)` have no such error: a count below one takes no item, and skips none."))

_add(ErrorMessage("CE2132", Severity.ERROR,
    "the extension declares the type parameter '{name}', and its target does not hold it",
    Category.TYPE, "An extension declares the type parameters of its target in the `extend@(...)` list: `extend@(T) Box@(T) f()`, `extend@(T: Clone) T[] g()`, `extend@(K, V) HashMap@(K, V) h()` (#1442). The receiver of a call is the one source of the value of each parameter, so each declared parameter must be a whole argument of the target: a top-level `@(...)` argument, the element of an array target, or the item of an `Iterator@(...)` target. A parameter that the target does not hold can never be solved. A generic function can declare a parameter that no argument holds, because the call can write it (`f@(i32)()`), but a call of an extension method has no place for the parameters of the target. Write the parameter in the target, or remove it from the list. A method-level parameter goes in the list of the method: `extend@(T) Box@(T) map@(U)(...)`."))

_add(ErrorMessage("CE2133", Severity.ERROR,
    "the extension declares the type parameter '{name}' twice",
    Category.TYPE, "The `extend@(...)` list of an extension declares each type parameter of its target one time (#1442): `extend@(K, V) HashMap@(K, V) f()`. A name written twice (`extend@(T, T) Box@(T) f()`) declares nothing new, and a target could not tell the two apart. Remove the second name, or give it a name of its own. The compiler reports the second one."))

_add(ErrorMessage("CE2134", Severity.ERROR,
    "cannot call '{method}' on '{type}': the method writes or takes its receiver",
    Category.TYPE, "A `List@(T)` lends its elements as a `T[]` at a receiver that no method of the `List` answers, but only when the `T[]` method reads its receiver: a plain or a `peek self`. A method with a `poke self` or a `nom self` receiver could grow or free the `List` through the view, so the lend is refused, and the help gives the rule. `xs.fill(0)` on a `List@(i32)` is this error, because `i32[].fill` writes its receiver. Write the `List` method that does the work, or make a `T[]` of the elements and call the method on it. The same refusal at a parameter is CE2006, with the same help. Until #1391 this refusal was CE2008 'undefined function', which is false: the method exists."))

_add(ErrorMessage("CE2135", Severity.ERROR,
    "this statement only names a value, and nothing uses it",
    Category.TYPE, "A statement that is only a name or a place reads a value that nothing uses: a local, a parameter, a constant, a `var`, a function name with no call (`f`), a field (`p.n`), an element (`b[0]`), a tuple element (`t.0`) and a slice (`b[0..1]`), with or without parentheses, and a `peek` or a `poke` of one. The inline body of a `match` arm is a statement too, so `1 -> b` is this error. The line is a mistake each time: a call without its `(...)`, or a value that the writer forgot to use. The owner keeps the value, so a statement that also dropped it freed it two times; before this code the program compiled and stopped at run time (#1652). A statement that makes a new value stays legal, and frees it: a call, a `??`, an operator and a literal (`_ -> 0`). A name or a field that does not exist has its own error only. A part of a new value (`make().n`) is this error too, although the call has an effect: write the call alone to keep it. Use the value, or remove the name or the place."))

_add(ErrorMessage("CE2136", Severity.ERROR,
    "the copy of '{method}' for the receiver '{receiver}' fails, because the receiver lends its items: {message}",
    Category.TYPE, "In a method of `extend@(T) Iterator@(T)`, `T` is the value type of the item in each item mode (docs/design/iteration.md, ruling 13). So a written `Iterator@(T)` has owned items: it can hold `self.clone_each()` in each copy. The template is checked one time, with a `self` whose items are owned. A receiver that lends its items (`Iterator@(peek string)`) is another type, so a place where the body gives `self` to a written `Iterator@(T)` fails only in the copy for that receiver: an argument of a generic function with an `Iterator@(U)` parameter, of a function value, or of a method parameter, and the text gives the fault of the copy. A binding of `self` is the type of `self` in each copy: `let peek Iterator@(T) c = self` is legal (#1657). Until #1657 this fault was the internal error CE0149. Call the method on an iterator with owned items (`.clone_each()`), or give the binding of `self` to the call in the place of a written `Iterator@(T)`."))
