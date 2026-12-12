"""Syntax errors (CE6xxx) -- the parser's own diagnostics."""
from __future__ import annotations

from sushi_lang.internals.errors.registry import (
    Category,
    ErrorMessage,
    Severity,
    _add,
)


# Syntax errors (CE6xxx) -- the parser's own diagnostics
_add(ErrorMessage("CE6001", Severity.ERROR,
    "unexpected token '{token}'",
    Category.SYNTAX, "The parser reached a token that cannot appear here."))

_add(ErrorMessage("CE6002", Severity.ERROR,
    "unexpected character '{char}'",
    Category.SYNTAX, "The character is not part of any Sushi token."))

_add(ErrorMessage("CE6003", Severity.ERROR,
    "unexpected end of file",
    Category.SYNTAX, "The source ended in the middle of a construct."))

_add(ErrorMessage("CE6004", Severity.ERROR,
    "inconsistent indentation: dedent to column {got}, expected column {expected}",
    Category.SYNTAX, "A dedent must return to a column that an enclosing block opened."))

_add(ErrorMessage("CE6005", Severity.ERROR,
    "could not tokenize input",
    Category.SYNTAX, "The lexer failed on this input."))

_add(ErrorMessage("CE6006", Severity.ERROR,
    "malformed numeric literal '{literal}': {reason}",
    Category.SYNTAX, "An underscore groups the digits of a numeric literal. One underscore, "
                     "between two digits -- so not after the base prefix, not doubled, and "
                     "not next to a point or an exponent marker."))

_add(ErrorMessage("CE6010", Severity.ERROR,
    "could not parse the interpolated expression '{expr}'",
    Category.SYNTAX, "The text between {braces} in a string literal must be a valid expression."))

# Documentation blocks (docs/design/documentation.md sections 2 and 7). All three are
# raised from a lexer callback, at lex time, before the AST builder has an opinion.
_add(ErrorMessage("CE6011", Severity.ERROR,
    "a documentation block is opened here and never closed",
    Category.SYNTAX, "A `##:` opens a documentation block, and a `:##` closes it. The "
                     "closer is on the opening line, or it is line-initial. Treating an "
                     "unmatched opener as a comment would let a whole documented API "
                     "vanish from a build with no signal."))

_add(ErrorMessage("CE6012", Severity.ERROR,
    "a documentation block is closed here, but never opened",
    Category.SYNTAX, "A `:##` closes a documentation block that a `##:` opened. The two "
                     "delimiters are asymmetric on purpose: they let the compiler say "
                     "which of the two mistakes was made."))

_add(ErrorMessage("CE6013", Severity.ERROR,
    "a documentation block is opened inside a documentation block",
    Category.SYNTAX, "Documentation blocks do not nest: a block ends at the first closer "
                     "that qualifies. A line-initial `##:` in the interior means the "
                     "enclosing block swallowed the blocks between the two openers. This "
                     "is the signal GCC gives for a `/*` inside a block comment."))

_add(ErrorMessage("CE6014", Severity.ERROR,
    "malformed byte literal '{literal}': {reason}",
    Category.SYNTAX, "A byte literal `a'x'` holds exactly one character from 0 to 127, or "
                     "exactly one escape: `\\n`, `\\t`, `\\r`, `\\0`, `\\\\`, `\\'`, `\\\"` or "
                     "`\\xNN` with two hex digits. The reason names the fault: empty, more "
                     "than one character, unknown escape, or `\\x` without two hex digits."))

_add(ErrorMessage("CE6015", Severity.ERROR,
    "the character '{char}' is not one byte",
    Category.SYNTAX, "A Sushi string is UTF-8, so a character above 127 is two to four "
                     "bytes, and one byte literal cannot hold it. The help gives the UTF-8 "
                     "bytes and the escape for a byte from 128 to 255. No character set is "
                     "assumed."))

_add(ErrorMessage("CE6016", Severity.ERROR,
    "the escape '{escape}' is not legal in a {literal_kind} literal: {reason}",
    Category.SYNTAX, "Every string holds valid UTF-8 text. In a string, `\\x` goes up to "
                     "`\\x7f`. In a byte literal, `a'\\xe9'` is the one byte 233. In a string, "
                     "the same spelling would be the character U+00E9, which is two bytes. "
                     "The help gives the `\\u` escape of the character and the byte for a "
                     "`u8[]`. A `\\u` escape of a surrogate (U+D800 to U+DFFF) has no UTF-8 "
                     "form and is refused too. A char literal `'x'` uses the escapes of a "
                     "string through the same decoder, so it refuses the same escapes, and "
                     "the message names the kind of the literal: string or char. Rust "
                     "refuses the same escapes in a `str`."))

_add(ErrorMessage("CE6017", Severity.ERROR,
    "unknown escape '{escape}' in a {literal_kind} literal: {reason}",
    Category.SYNTAX, "A string literal takes only the escapes in the table: `\\n`, `\\t`, "
                     "`\\r`, `\\0`, `\\\\`, `\\\"`, `\\'`, `\\{`, `\\}`, `\\xNN` with two hex "
                     "digits and `\\uNNNN` with four. Any other backslash is refused: the "
                     "compiler kept `\"\\q\"` as the two characters `\\q` before, so a typo in "
                     "an escape gave wrong text with no signal. Write `\\\\` for a backslash. "
                     "A char literal takes the same table and refuses the same escapes; the "
                     "message names the kind of the literal: string or char. A byte literal "
                     "refuses an unknown escape too (CE6014). Rust refuses the same escapes "
                     "in a `str`."))

_add(ErrorMessage("CE6018", Severity.ERROR,
    "malformed char literal '{literal}': {reason}",
    Category.SYNTAX, "A char literal `'x'` holds exactly one Unicode scalar value: one "
                     "character, or one escape of the string table. An empty literal is "
                     "refused, and so is a literal of two or more characters: single "
                     "quotes write a `char`, and double quotes write a string, so the help "
                     "gives the string. In that string a double quote and a brace take a "
                     "backslash, so `'{x}'` gives `\"\\{x\\}\"`, which does not "
                     "interpolate `x`. A character that the eye reads as one can be two "
                     "scalar values (a letter and a combining mark); it is a string too. A "
                     "refused escape is CE6016 or CE6017, as in a string."))

_add(ErrorMessage("CE6101", Severity.ERROR,
    "nested function definitions are not supported",
    Category.SYNTAX, "A function may only be defined at the top level. Use a lambda for a "
                     "local callable."))

_add(ErrorMessage("CE6103", Severity.ERROR,
    "a perk implementation method cannot be marked `public`",
    Category.SYNTAX, "Ruling 2 of `docs/design/visibility.md`: an implementation carries no marker, because it is exactly as visible as the type it is attached to. A private type cannot be named, constructed or received in another unit, so its methods are already unreachable there, and a public type's methods are reachable wherever the type is. The marker used to parse here and be stored on the method, where nothing read it. Remove it, and mark the target type instead."))

_add(ErrorMessage("CE6102", Severity.ERROR,
    "explicit type arguments are only supported on direct function calls",
    Category.SYNTAX, "The `@(...)` type-argument list may appear only on a call to a named "
                     "free function, not on a method call or an indirect call."))

_add(ErrorMessage("CE6104", Severity.ERROR,
    "the named argument '{name}:' is only supported in a struct construction",
    Category.SYNTAX, "A named argument names a FIELD, and a struct declaration is the only "
                     "declaration that gives a name to each position at the call site. A "
                     "function parameter, a method parameter and an enum payload have no "
                     "such name, so the compiler read the arguments by position and "
                     "ignored the labels: `p.moved(dy: 5)` against `(i32 dx, i32 dy)` "
                     "wrote the wrong slot on a program the compiler accepted (#563). The "
                     "grammar takes `name: value` in every argument list, because the "
                     "parser cannot know what the callee is; the rule is refused where the "
                     "callee is known, which is the typecheck pass, as CE6102 is. Write "
                     "the arguments in declaration order."))

_add(ErrorMessage("CE6105", Severity.ERROR,
    "invalid tuple element: {reason}",
    Category.SYNTAX, "A tuple TYPE and a `let` destructure share one list rule, `(elem, elem, ...)`, and the token after the `)` tells them apart: `=` is a destructure, a NAME is a typed binding. The AST builder judges each element by its position. In a TYPE position every element is a type and nothing else: a name (`(i32 quot, i32 rem)`) and a `_` are refused, because a tuple has no named elements (ruling 9 of the tuple design) -- a record with names is a struct. In a DESTRUCTURE position an element is a bare name (`q`, the type is the element type), a typed name (`i32 q`), a `_`, or a nested destructure (`(a, b)`); a type with no name (`i32` alone) binds nothing and is refused. Added with tuples (docs/design/tuples.md)."))

_add(ErrorMessage("CE6106", Severity.ERROR,
    "'.{index}' is not a tuple element index: {reason}",
    Category.SYNTAX, "A tuple element is read with `.N`, where N is a plain decimal number that starts at 0: `t.0`, `t.1`, and `t.0.1` for an element of a nested tuple. The element type depends on the index, so the index is a literal and never a value (`t[i]` is not a tuple access). The lexer reads `t.0.1` as `t` `.` and the number `0.1`, and the builder splits it in two steps; a number with an underscore (`t.0_1`), an exponent (`t.1e3`) or a leading zero (`t.01`) names no element and is refused here. Added with tuples (docs/design/tuples.md)."))

_add(ErrorMessage("CE6107", Severity.ERROR,
    "a tuple element takes no mode: '{mode}'",
    Category.SYNTAX, "A destructure element is a name, a typed name, a `_` or a nested destructure, and it carries no `peek`, `poke` or `nom`: a binder OWNS its element when the destructure takes an owned value (a temporary, or an owned local, which the destructure spends), and BORROWS it when the value is a borrow (a parameter, a field, a binding). So `let (peek i32 a, b) = t` is refused (spec decision D1 of the tuple design; a later change can add a mode). A tuple TYPE takes no mode on an element either: a tuple holds values, and a reference is a parameter or a `let` mode. The one exception is the tuple ITEM of an iterator: `Iterator@((i32, peek string))` lends that element, at the top of the item only, so a tuple nested in the item takes no mode (#1227, docs/design/iteration.md). Added with tuples (docs/design/tuples.md)."))

_add(ErrorMessage("CE6109", Severity.ERROR,
    "'{place}' is written twice in one destructuring rebind",
    Category.SYNTAX, "A destructuring rebind `(a, b) := v` evaluates all of `v` first and then assigns each target from left to right (rulings 13 and 16 of the tuple design). A place written twice, as in `(a, a) := (1, 2)` or `(p.x, p.x) := f()`, gets two values, and the second assignment silently replaces the first. So the same place twice in the target, nested targets included, is refused, with a note at its first position. The check compares the written places: a name, a field chain, a tuple element, and an index that is a literal or a name. Two different places of one value are legal: `(p.x, p.y) := (p.y, p.x)` is a swap, and `(i, xs[i]) := (1, 9)` assigns `i` first, so `xs[i]` reads the new `i`. Added with tuples (docs/design/tuples.md)."))
_add(ErrorMessage("CE6110", Severity.ERROR,
    "the bound '{param}: {perks}' can stand only in a type-parameter list",
    Category.SYNTAX, "A bound stands in the type-parameter list of a declaration: `fn f@(T: Clone)`, `struct S@(T: Clone)`, `extend@(T: Clone) List@(T) filter(...)` (#1442). The grammar accepts `NAME: Perk` in every type-argument list and as a parenthesized type, because the parser cannot know the position. The AST builder refuses it in every position: a `let` type, a parameter type, a return type, a field, an explicit type argument of a call, a conversion source, and an extension target, at the top level or inside an argument (`extend List@(T: Clone)`, `extend (T: Clone)[]`, `extend Box@(List@(T: Clone))`). From #1070 to #1442 the top level of an extension target took a bound; the `extend@(...)` list replaced that form."))

_add(ErrorMessage("CE6111", Severity.ERROR,
    "'dont_panic' cannot stand on {position}: {reason}",
    Category.SYNTAX, "The `dont_panic because \"<reason>\"` marker removes the bounds check of each `[]` in the body of the declaration that carries it (docs/design/dont-panic.md). So it stands only on a named declaration with a body: a free function, a static, an extension method, a perk implementation method, a perk method with a default body and a conversion (ruling D4). A perk method with no body and an extern have no body, and the marker on one would remove nothing. A lambda is refused because the lift pass makes it a function of its own, which can run after the marked function returned, outside the guards that the `because` text states (ruling D5). The marker also does not reach a lambda in a marked body: the indexes there keep their check. The grammar accepts the marker in the three positions only so that the AST builder can tell which position it is."))
