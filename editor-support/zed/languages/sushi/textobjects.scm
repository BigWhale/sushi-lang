(function_definition
  body: (_) @function.inside) @function.around

(extension_definition
  body: (_) @function.inside) @function.around

(implementation_method
  body: (_) @function.inside) @function.around

(perk_method
  body: (_) @function.inside) @function.around

(conversion_definition
  body: (_) @function.inside) @function.around

(lambda
  body: (_) @function.inside) @function.around

(block_lambda
  body: (_) @function.inside) @function.around

(struct_definition
  body: (_) @class.inside) @class.around

(enum_definition
  body: (_) @class.inside) @class.around

(error_definition
  body: (_) @class.inside) @class.around

(perk_definition
  body: (_) @class.inside) @class.around

(perk_implementation
  body: (_) @class.inside) @class.around

(external_block
  body: (_) @class.inside) @class.around

(comment)+ @comment.around

(doc_block) @comment.around
