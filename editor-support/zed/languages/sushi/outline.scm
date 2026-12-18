(doc_block) @annotation

(use_declaration
  (visibility)? @context
  "use" @context
  path: (_) @name) @item

(const_declaration
  (visibility)? @context
  "const" @context
  name: (_) @name) @item

(var_declaration
  (visibility)? @context
  "var" @context
  name: (_) @name) @item

(struct_definition
  (visibility)? @context
  "struct" @context
  name: (_) @name) @item

(field_declaration
  name: (_) @name) @item

(enum_definition
  (visibility)? @context
  "enum" @context
  name: (_) @name) @item

(error_definition
  (visibility)? @context
  "error" @context
  name: (_) @name) @item

(enum_variant
  name: (_) @name) @item

(perk_definition
  (visibility)? @context
  "perk" @context
  name: (_) @name) @item

(perk_method
  "static"? @context
  "fn" @context
  name: (_) @name) @item

(function_definition
  (visibility)? @context
  "fn" @context
  name: (_) @name) @item

(extension_definition
  (visibility)? @context
  "extend" @context
  target: (_) @context
  "static"? @context
  name: (_) @name) @item

(perk_implementation
  "extend" @context
  target: (_) @name
  "with" @context
  perk: (_) @name) @item

(implementation_method
  "static"? @context
  "fn" @context
  name: (_) @name) @item

(conversion_definition
  "extend" @context
  source: (_) @name
  "as" @context
  target: (_) @name) @item

(external_block
  "external" @context
  name: (_) @name) @item

(external_function
  "fn" @context
  name: (_) @name) @item
