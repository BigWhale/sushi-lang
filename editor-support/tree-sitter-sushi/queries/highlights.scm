; Zed applies the LAST pattern that matches a node. The general conventions stand
; first, and the specific patterns after them override them.

; Conventions
(identifier) @variable

((identifier) @type
  (#match? @type "^[A-Z][a-z0-9]+([A-Z][A-Za-z0-9]*)*$"))

((identifier) @constant
  (#match? @constant "^_*[A-Z][A-Z0-9_]*$"))

((identifier) @variable.special
  (#eq? @variable.special "self"))

; Types
(type_identifier) @type

((type_identifier) @type.builtin
  (#eq? @type.builtin "Self"))

[
  (primitive_type)
  (blank_type)
  (never_type)
] @type.builtin

; Declarations
(function_definition
  name: (identifier) @function)

(external_function
  name: (identifier) @function)

(method_identifier) @function.method

(const_declaration
  name: (identifier) @constant)

(var_declaration
  name: (identifier) @variable)

(external_variable
  name: (identifier) @variable)

(external_block
  name: (identifier) @variable)

(field_declaration
  name: (identifier) @property)

(enum_variant
  name: (identifier) @constant @variant)

(parameter
  name: (identifier) @variable.parameter)

(variadic_parameter
  name: (identifier) @variable.parameter)

(self_parameter
  name: (identifier) @variable.special)

(lambda_parameter
  name: (identifier) @variable.parameter)

(type_parameter
  name: (type_identifier) @type)

; Calls and access
(call_expression
  function: (identifier) @function)

((call_expression
  function: (identifier) @constructor)
  (#match? @constructor "^[A-Z]"))

(field_identifier) @property

((field_expression
  value: (identifier) @type
  field: (field_identifier) @constant @variant)
  (#match? @type "^[A-Z]")
  (#match? @constant "^[A-Z][a-z]"))

(call_expression
  function: (field_expression
    field: (field_identifier) @function.method))

((call_expression
  function: (field_expression
    value: (identifier) @type
    field: (field_identifier) @constructor))
  (#match? @type "^[A-Z]")
  (#match? @constructor "^[A-Z]"))

(named_argument
  name: (identifier) @property)

(variant_identifier) @constant @variant

; Literals
[
  (integer)
  (float)
] @number

(boolean) @boolean @constant.builtin

(blank) @constant.builtin

(wildcard) @variable.special

(string) @string

(char) @string

(byte) @string.special

(escape_sequence) @string.escape

(interpolation
  "{" @punctuation.special
  "}" @punctuation.special)

(use_declaration
  path: (string) @string.special)

(stdlib_path) @string.special

(library_path) @string.special

(path_segment
  (identifier) @string.special)

(external_block
  abi: (string) @string.special)

; Comments
(comment) @comment

(doc_block) @comment.doc

; Keywords
[
  "use"
  "lib"
  "as"
  "const"
  "var"
  "struct"
  "opaque"
  "enum"
  "error"
  "perk"
  "fn"
  "extend"
  "with"
  "static"
  "unsafe"
  "external"
  "link"
  "because"
  "dont_panic"
  "let"
  "if"
  "elif"
  "else"
  "while"
  "foreach"
  "expand"
  "in"
  "match"
  "break"
  "continue"
  "return"
  "and"
  "or"
  "xor"
  "not"
] @keyword

(visibility) @keyword

(borrow_mode) @keyword

(nom) @keyword

[
  "print"
  "println"
  "assert"
  "new"
  "from"
] @function @function.builtin

; Operators
[
  "+"
  "-"
  "*"
  "/"
  "%"
  "=="
  "!="
  "<"
  ">"
  "<="
  ">="
  "<<"
  ">>"
  "&"
  "|"
  "^"
  "~"
  "!"
  "&&"
  "||"
  "^^"
  "="
  ":="
  "->"
  ".."
  "..="
  "..."
  "@"
] @operator

(try_operator) @operator

(variadic_marker) @operator

; Punctuation
[
  "("
  ")"
  "["
  "]"
] @punctuation.bracket

[
  ","
  "."
  ":"
  ";"
] @punctuation.delimiter

(lambda
  "|" @punctuation.bracket)

(block_lambda
  "|" @punctuation.bracket)
