; Generated from editor-support/zed/languages/sushi/highlights.scm by
; scripts/sync_queries.py. Do not edit. The FIRST pattern that matches a node applies.

(block_lambda
  "|" @punctuation.bracket)

(lambda
  "|" @punctuation.bracket)

[
  ","
  "."
  ":"
  ";"
] @punctuation.delimiter

[
  "("
  ")"
  "["
  "]"
] @punctuation.bracket

(variadic_marker) @operator

(try_operator) @operator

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

[
  "print"
  "println"
  "assert"
  "new"
  "from"
] @function @function.builtin

(nom) @keyword

(borrow_mode) @keyword

(visibility) @keyword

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

(doc_block) @comment.doc

(comment) @comment

(external_block
  abi: (string) @string.special)

(path_segment
  (identifier) @string.special)

(library_path) @string.special

(stdlib_path) @string.special

(use_declaration
  path: (string) @string.special)

(interpolation
  "{" @punctuation.special
  "}" @punctuation.special)

(escape_sequence) @string.escape

(byte) @string.special

(char) @string

(string) @string

(wildcard) @variable.special

(blank) @constant.builtin

(boolean) @boolean @constant.builtin

[
  (integer)
  (float)
] @number

(variant_identifier) @constant @variant

(named_argument
  name: (identifier) @property)

((field_expression
  value: (identifier) @type
  field: (field_identifier) @constant @variant)
  (#match? @type "^[A-Z]")
  (#match? @constant "^[A-Z][a-z]"))

((call_expression
  function: (field_expression
    value: (identifier) @type
    field: (field_identifier) @constructor))
  (#match? @type "^[A-Z]")
  (#match? @constructor "^[A-Z]"))

(call_expression
  function: (field_expression
    field: (field_identifier) @function.method))

(field_identifier) @property

((call_expression
  function: (identifier) @constructor)
  (#match? @constructor "^[A-Z]"))

(call_expression
  function: (identifier) @function)

(type_parameter
  name: (type_identifier) @type)

(lambda_parameter
  name: (identifier) @variable.parameter)

(self_parameter
  name: (identifier) @variable.special)

(variadic_parameter
  name: (identifier) @variable.parameter)

(parameter
  name: (identifier) @variable.parameter)

(enum_variant
  name: (identifier) @constant @variant)

(field_declaration
  name: (identifier) @property)

(external_block
  name: (identifier) @variable)

(external_variable
  name: (identifier) @variable)

(var_declaration
  name: (identifier) @variable)

(const_declaration
  name: (identifier) @constant)

(method_identifier) @function.method

(external_function
  name: (identifier) @function)

(function_definition
  name: (identifier) @function)

[
  (primitive_type)
  (blank_type)
  (never_type)
] @type.builtin

((type_identifier) @type.builtin
  (#eq? @type.builtin "Self"))

(type_identifier) @type

((identifier) @variable.special
  (#eq? @variable.special "self"))

((identifier) @constant
  (#match? @constant "^_*[A-Z][A-Z0-9_]*$"))

((identifier) @type
  (#match? @type "^[A-Z][a-z0-9]+([A-Z][A-Za-z0-9]*)*$"))

(identifier) @variable
