/**
 * Tree-sitter grammar for the Sushi language.
 *
 * The authority is sushi_lang/grammar.lark. This grammar follows its structure, and it
 * accepts some forms that the compiler refuses later, so that an editor can show them.
 */

/// <reference types="tree-sitter-cli/dsl" />
// @ts-check

const PREC = {
  lambda: -1,
  or: 1,
  xor: 2,
  and: 3,
  bit_or: 4,
  bit_xor: 5,
  bit_and: 6,
  equality: 7,
  comparison: 8,
  range: 9,
  shift: 10,
  cast: 11,
  add: 12,
  mul: 13,
  unary: 14,
  postfix: 15,
};

const PRIMITIVE_TYPES = [
  'i8', 'i16', 'i32', 'i64',
  'u8', 'u16', 'u32', 'u64',
  'f32', 'f64',
  'bool', 'char', 'string',
];

const commaSep1 = (rule) => seq(rule, repeat(seq(',', rule)));
const commaSep = (rule) => optional(commaSep1(rule));

module.exports = grammar({
  name: 'sushi',

  externals: ($) => [
    $._newline,
    $._indent,
    $._dedent,
    $.doc_block,
    $._error_sentinel,
  ],

  extras: ($) => [/[ \t\f\r\n]/, $.comment, $.doc_block],

  word: ($) => $.identifier,

  supertypes: ($) => [$._expression, $._type, $._statement, $._definition],

  conflicts: ($) => [
  ],

  rules: {
    source_file: ($) => repeat($._definition),

    _definition: ($) => choice(
      $.use_declaration,
      $.const_declaration,
      $.var_declaration,
      $.struct_definition,
      $.enum_definition,
      $.error_definition,
      $.perk_definition,
      $.function_definition,
      $.extension_definition,
      $.perk_implementation,
      $.conversion_definition,
      $.external_block,
    ),

    visibility: (_) => 'public',

    // ---- use ----------------------------------------------------------------------

    use_declaration: ($) => seq(
      optional($.visibility),
      'use',
      field('path', choice($.stdlib_path, $.library_path, $.string)),
      optional(seq('as', field('alias', $.identifier))),
      $._newline,
    ),

    stdlib_path: ($) => seq('<', $._use_path, '>'),
    library_path: ($) => seq('<', 'lib', '/', $._use_path, '>'),
    _use_path: ($) => seq($.path_segment, repeat(seq('/', $.path_segment))),
    path_segment: ($) => choice($.identifier, alias('error', $.identifier)),

    // ---- const / var --------------------------------------------------------------

    const_declaration: ($) => seq(
      optional($.visibility),
      'const',
      field('type', $._type),
      field('name', $.identifier),
      '=',
      field('value', $._expression),
      $._newline,
    ),

    var_declaration: ($) => seq(
      optional($.visibility),
      'var',
      field('type', $._type),
      field('name', $.identifier),
      '=',
      field('value', $._expression),
      $._newline,
    ),

    // ---- struct / enum / error ----------------------------------------------------

    struct_definition: ($) => seq(
      optional(seq($.visibility, optional('opaque'))),
      'struct',
      field('name', alias($.identifier, $.type_identifier)),
      optional(field('type_parameters', $.type_parameters)),
      ':',
      field('body', $.field_list),
    ),

    field_list: ($) => seq($._newline, $._indent, repeat($.field_declaration), $._dedent),

    field_declaration: ($) => seq(
      field('type', $._type),
      field('name', $.identifier),
      $._newline,
    ),

    enum_definition: ($) => seq(
      optional($.visibility),
      'enum',
      $._enum_body,
    ),

    error_definition: ($) => seq(
      optional($.visibility),
      'error',
      $._enum_body,
    ),

    _enum_body: ($) => seq(
      field('name', alias($.identifier, $.type_identifier)),
      optional(field('type_parameters', $.type_parameters)),
      ':',
      field('body', $.variant_list),
    ),

    variant_list: ($) => seq($._newline, $._indent, repeat($.enum_variant), $._dedent),

    enum_variant: ($) => seq(
      field('name', $.identifier),
      optional(seq('(', commaSep($._type), ')')),
      $._newline,
    ),

    // ---- generics -----------------------------------------------------------------

    type_parameters: ($) => seq('@', '(', commaSep1($.type_parameter), ')'),

    type_parameter: ($) => seq(
      optional('...'),
      field('name', alias($.identifier, $.type_identifier)),
      optional($.perk_constraints),
    ),

    perk_constraints: ($) => seq(':', $.perk_constraint, repeat(seq('+', $.perk_constraint))),

    perk_constraint: ($) => seq(
      optional(seq(field('namespace', $.identifier), '.')),
      field('name', alias($.identifier, $.type_identifier)),
    ),

    // ---- perks --------------------------------------------------------------------

    perk_definition: ($) => seq(
      optional($.visibility),
      'perk',
      field('name', alias($.identifier, $.type_identifier)),
      optional(field('type_parameters', $.type_parameters)),
      choice(
        seq(optional($.perk_constraints), ':', field('body', $.perk_body)),
        seq($.perk_constraints, $._newline),
      ),
    ),

    perk_body: ($) => seq($._newline, $._indent, repeat($.perk_method), $._dedent),

    perk_method: ($) => seq(
      optional('static'),
      'fn',
      field('name', $._method_name),
      field('parameters', $.parameters),
      field('return_type', $._type),
      optional($.error_channel),
      optional($.dont_panic),
      choice($._newline, seq(':', field('body', $.block))),
    ),

    // ---- FFI ----------------------------------------------------------------------

    external_block: ($) => seq(
      'unsafe',
      'external',
      field('abi', $.string),
      optional(seq('link', commaSep1($.string))),
      'as',
      field('name', $.identifier),
      optional(seq('because', field('reason', $.string))),
      ':',
      field('body', $.external_body),
    ),

    external_body: ($) => seq(
      $._newline,
      $._indent,
      repeat(choice($.external_function, $.external_variable)),
      $._dedent,
    ),

    external_function: ($) => seq(
      'fn',
      field('name', $.identifier),
      field('parameters', $.external_parameters),
      field('return_type', $._type),
      optional($.dont_panic),
      '=',
      field('symbol', $._link_name),
      $._newline,
    ),

    external_variable: ($) => seq(
      'var',
      field('type', $._type),
      field('name', $.identifier),
      '=',
      field('symbol', $._link_name),
      $._newline,
    ),

    _link_name: ($) => choice($.string, $.identifier, $.scoped_identifier),

    external_parameters: ($) => seq(
      '(',
      optional(choice(
        seq(commaSep1($.parameter), optional(seq(',', $.variadic_marker))),
        $.variadic_marker,
      )),
      ')',
    ),

    variadic_marker: (_) => '...',

    // ---- extend -------------------------------------------------------------------

    extension_definition: ($) => seq(
      optional($.visibility),
      'extend',
      optional(field('type_parameters', $.type_parameters)),
      field('target', $._type),
      optional('static'),
      field('name', $._method_name),
      optional(field('method_type_parameters', $.type_parameters)),
      field('parameters', $.parameters),
      field('return_type', $._type),
      optional($.error_channel),
      optional($.dont_panic),
      ':',
      field('body', $.block),
    ),

    perk_implementation: ($) => seq(
      'extend',
      optional(field('type_parameters', $.type_parameters)),
      field('target', $._type),
      'with',
      field('perk', $.perk_constraint),
      choice(
        $._newline,
        seq(':', field('body', $.implementation_body)),
      ),
    ),

    implementation_body: ($) => seq(
      $._newline,
      $._indent,
      repeat($.implementation_method),
      $._dedent,
    ),

    implementation_method: ($) => seq(
      optional('static'),
      optional($.visibility),
      'fn',
      field('name', $._method_name),
      optional(field('type_parameters', $.type_parameters)),
      field('parameters', $.parameters),
      optional(field('return_type', $._type)),
      optional($.error_channel),
      optional($.dont_panic),
      ':',
      field('body', $.block),
    ),

    conversion_definition: ($) => seq(
      'extend',
      field('source', $._type),
      'as',
      field('target', $._type),
      optional($.dont_panic),
      ':',
      field('body', $.block),
    ),

    _method_name: ($) => choice(
      alias($.identifier, $.method_identifier),
      alias(choice('new', 'extend'), $.method_identifier),
    ),

    // ---- functions ----------------------------------------------------------------

    function_definition: ($) => seq(
      optional($.visibility),
      'fn',
      field('name', $.identifier),
      optional(field('type_parameters', $.type_parameters)),
      field('parameters', $.parameters),
      optional(field('return_type', $._type)),
      optional($.error_channel),
      optional($.dont_panic),
      ':',
      field('body', $.block),
    ),

    error_channel: ($) => prec.right(seq('|', field('type', $._type))),

    dont_panic: ($) => seq('dont_panic', 'because', field('reason', $.string)),

    parameters: ($) => seq('(', commaSep(choice($.parameter, $.variadic_parameter, $.self_parameter)), ')'),

    parameter: ($) => seq(
      optional($.nom),
      field('type', $._type),
      field('name', $.identifier),
    ),

    variadic_parameter: ($) => seq(
      '...',
      field('type', $._type),
      field('name', $.identifier),
    ),

    self_parameter: ($) => seq(
      choice($.borrow_mode, $.nom),
      field('name', $.identifier),
    ),

    borrow_mode: (_) => choice('peek', 'poke'),
    nom: (_) => 'nom',

    block: ($) => seq($._newline, $._indent, repeat($._statement), $._dedent),

    // ---- statements ---------------------------------------------------------------

    _statement: ($) => choice(
      $.function_definition,
      $.return_statement,
      $.print_statement,
      $.let_statement,
      $.let_destructure,
      $.rebind_statement,
      $.expression_statement,
      $.if_statement,
      $.while_statement,
      $.foreach_statement,
      $.expand_statement,
      $.match_statement,
      $.break_statement,
      $.continue_statement,
      $.assert_statement,
    ),

    return_statement: ($) => seq('return', optional($.nom), field('value', $._expression), $._newline),

    print_statement: ($) => seq(choice('print', 'println'), '(', field('value', $._expression), ')', $._newline),

    assert_statement: ($) => seq(
      'assert',
      '(',
      field('condition', $._expression),
      optional(seq(',', field('message', $._expression))),
      ')',
      $._newline,
    ),

    let_statement: ($) => seq(
      'let',
      optional(field('type', $._type)),
      field('name', $.identifier),
      '=',
      choice(
        seq(optional($.nom), field('value', $._expression), $._newline),
        field('value', $.block_lambda),
      ),
    ),

    let_destructure: ($) => seq(
      'let',
      field('pattern', $.tuple_list),
      '=',
      optional($.nom),
      field('value', $._expression),
      $._newline,
    ),

    rebind_statement: ($) => seq(
      field('left', $._expression),
      ':=',
      field('right', $._expression),
      $._newline,
    ),

    expression_statement: ($) => seq($._expression, $._newline),

    if_statement: ($) => seq(
      'if',
      '(',
      field('condition', $._expression),
      ')',
      ':',
      field('consequence', $.block),
      repeat($.elif_clause),
      optional($.else_clause),
    ),

    elif_clause: ($) => seq('elif', '(', field('condition', $._expression), ')', ':', field('consequence', $.block)),

    else_clause: ($) => seq('else', ':', field('body', $.block)),

    while_statement: ($) => seq('while', '(', field('condition', $._expression), ')', ':', field('body', $.block)),

    foreach_statement: ($) => seq(
      'foreach',
      '(',
      choice(
        seq(
          optional(field('type', $._type)),
          field('binding', choice($.identifier, $.wildcard)),
          optional(alias('??', $.try_operator)),
        ),
        field('binding', $.tuple_list),
        seq($.borrow_mode, field('binding', choice($.identifier, $.wildcard))),
      ),
      'in',
      field('iterable', $._expression),
      ')',
      ':',
      field('body', $.block),
    ),

    expand_statement: ($) => seq(
      'expand',
      '(',
      field('binding', choice($.identifier, $.wildcard)),
      'in',
      field('iterable', $._expression),
      ')',
      ':',
      field('body', $.block),
    ),

    break_statement: ($) => seq('break', $._newline),
    continue_statement: ($) => seq('continue', $._newline),

    match_statement: ($) => seq(
      'match',
      optional($.nom),
      field('value', $._expression),
      ':',
      $._newline,
      $._indent,
      repeat1($.match_arm),
      $._dedent,
    ),

    match_arm: ($) => seq(
      field('pattern', choice($._arm_pattern, $.alternative_pattern)),
      '->',
      field('body', choice(
        $.block,
        $.return_statement,
        $.print_statement,
        $.assert_statement,
        $.rebind_statement,
        $.expression_statement,
        $.break_statement,
        $.continue_statement,
      )),
    ),

    // ---- patterns -----------------------------------------------------------------

    _arm_pattern: ($) => choice(
      $.enum_pattern,
      $._literal_pattern,
      $.range_pattern,
      $.wildcard,
      $.tuple_pattern,
    ),

    alternative_pattern: ($) => seq($._arm_pattern, repeat1(seq('|', $._arm_pattern))),

    enum_pattern: ($) => seq(
      optional(seq(field('namespace', $.identifier), '.')),
      field('type', alias($.identifier, $.type_identifier)),
      '.',
      field('variant', alias($.identifier, $.variant_identifier)),
      optional(seq('(', commaSep($._pattern_slot), ')')),
    ),

    _pattern_slot: ($) => choice($._pattern_item, alias($.item_alternatives, $.alternative_pattern)),

    item_alternatives: ($) => seq($._pattern_item, repeat1(seq('|', $._pattern_item))),

    _pattern_item: ($) => choice(
      $.enum_pattern,
      $.identifier,
      $.wildcard,
      $.own_pattern,
      $.tuple_pattern,
      $._literal_pattern,
      $.range_pattern,
      $.binding_pattern,
    ),

    binding_pattern: ($) => seq(choice($.borrow_mode, $.nom), field('name', $.identifier)),

    own_pattern: ($) => seq(field('type', alias($.identifier, $.type_identifier)), '(', $._pattern_slot, ')'),

    tuple_pattern: ($) => seq('(', $._pattern_slot, ',', commaSep1($._pattern_slot), ')'),

    _literal_pattern: ($) => choice(
      $.negative_literal,
      $.integer,
      $.byte,
      $.string,
      $.char,
      $.boolean,
    ),

    negative_literal: ($) => seq('-', $.integer),

    range_pattern: ($) => seq($._literal_pattern, choice('..', '..='), $._literal_pattern),

    wildcard: (_) => '_',

    // ---- types --------------------------------------------------------------------

    _type: ($) => choice(
      $.reference_type,
      $.function_type,
      $.array_type,
      $._type_name,
      $.primitive_type,
      $.blank_type,
      $.never_type,
      $.parenthesized_type,
      $.bounded_type,
      $.tuple_type,
    ),

    _type_name: ($) => choice(
      alias($.identifier, $.type_identifier),
      $.qualified_type,
      $.generic_type,
    ),

    qualified_type: ($) => prec(1, seq(
      field('namespace', $.identifier),
      '.',
      field('name', alias($.identifier, $.type_identifier)),
    )),

    generic_type: ($) => prec(1, seq(
      field('name', choice(alias($.identifier, $.type_identifier), $.qualified_type)),
      field('arguments', $.type_arguments),
    )),

    type_arguments: ($) => seq('@', '(', commaSep1(choice($._type, $.bounded_type_argument)), ')'),

    bounded_type_argument: ($) => seq(alias($.identifier, $.type_identifier), $.perk_constraints),

    primitive_type: (_) => choice(...PRIMITIVE_TYPES),

    blank_type: (_) => '~',
    never_type: (_) => '!',

    reference_type: ($) => prec.right(seq($.borrow_mode, field('type', $._type))),

    function_type: ($) => prec.right(seq(
      'fn',
      '(',
      commaSep(seq(optional($.nom), $._type)),
      ')',
      '->',
      field('return_type', $._type),
      optional($.error_channel),
    )),

    array_type: ($) => prec(1, seq(
      field('element', $._type),
      '[',
      optional(field('size', $._array_size)),
      ']',
    )),

    _array_size: ($) => choice($.integer, $.identifier, $.scoped_identifier),

    parenthesized_type: ($) => seq('(', $._type, ')'),

    bounded_type: ($) => seq('(', alias($.identifier, $.type_identifier), $.perk_constraints, ')'),

    tuple_type: ($) => $.tuple_list,

    tuple_list: ($) => seq('(', $.tuple_element, ',', commaSep1($.tuple_element), ')'),

    tuple_element: ($) => choice(
      seq(field('type', $._type), optional(field('name', $.identifier))),
      $.wildcard,
    ),

    // ---- expressions --------------------------------------------------------------

    _expression: ($) => choice(
      $.binary_expression,
      $.range_expression,
      $.cast_expression,
      $.unary_expression,
      $.lambda,
      $._postfix,
    ),

    binary_expression: ($) => {
      const table = [
        [PREC.or, choice('or', '||')],
        [PREC.xor, choice('xor', '^^')],
        [PREC.and, choice('and', '&&')],
        [PREC.bit_or, '|'],
        [PREC.bit_xor, '^'],
        [PREC.bit_and, '&'],
        [PREC.equality, choice('==', '!=')],
        [PREC.comparison, choice('<', '>', '<=', '>=')],
        [PREC.shift, choice('<<', '>>')],
        [PREC.add, choice('+', '-')],
        [PREC.mul, choice('*', '/', '%')],
      ];
      return choice(...table.map(([p, op]) => prec.left(p, seq(
        field('left', $._expression),
        // @ts-ignore
        field('operator', op),
        field('right', $._expression),
      ))));
    },

    range_expression: ($) => prec.left(PREC.range, seq(
      field('start', $._expression),
      field('operator', choice('..', '..=')),
      field('end', $._expression),
    )),

    cast_expression: ($) => prec.left(PREC.cast, seq(
      field('value', $._expression),
      'as',
      field('type', $._type),
    )),

    unary_expression: ($) => prec(PREC.unary, seq(
      field('operator', choice('-', 'not', '!', '~', $.borrow_mode)),
      field('operand', $._expression),
    )),

    lambda: ($) => prec.right(PREC.lambda, seq(
      '|',
      field('parameters', $.lambda_parameters),
      '|',
      optional($.dont_panic),
      field('body', $._expression),
    )),

    block_lambda: ($) => seq(
      '|',
      field('parameters', $.lambda_parameters),
      '|',
      optional(seq('->', field('return_type', $._type), optional($.error_channel))),
      optional($.dont_panic),
      ':',
      field('body', $.block),
    ),

    lambda_parameters: ($) => choice('~', commaSep1($.lambda_parameter)),

    lambda_parameter: ($) => seq(
      optional($.nom),
      optional(field('type', $._type)),
      field('name', $.identifier),
    ),

    _postfix: ($) => choice(
      $.call_expression,
      $.field_expression,
      $.tuple_index_expression,
      $.index_expression,
      $.slice_expression,
      $.try_expression,
      $._primary,
    ),

    call_expression: ($) => prec(PREC.postfix, seq(
      field('function', $._expression),
      optional(field('type_arguments', $.type_arguments)),
      field('arguments', $.arguments),
    )),

    field_expression: ($) => prec(PREC.postfix, seq(
      field('value', $._expression),
      '.',
      field('field', choice(alias($.identifier, $.field_identifier), alias(choice('new', 'extend'), $.field_identifier))),
    )),

    tuple_index_expression: ($) => prec(PREC.postfix, seq(
      field('value', $._expression),
      '.',
      field('index', choice($.integer, $.float)),
    )),

    index_expression: ($) => prec(PREC.postfix, seq(
      field('value', $._expression),
      '[',
      field('index', $._expression),
      ']',
    )),

    slice_expression: ($) => prec(PREC.postfix, seq(
      field('value', $._expression),
      '[',
      field('start', $._expression),
      '..',
      ']',
    )),

    try_expression: ($) => prec(PREC.postfix, seq($._expression, alias('??', $.try_operator))),

    arguments: ($) => seq(
      '(',
      optional(choice(
        commaSep1($._argument),
        commaSep1($.named_argument),
      )),
      ')',
    ),

    _argument: ($) => choice(
      $._expression,
      $.spread_argument,
      $.nom_argument,
    ),

    spread_argument: ($) => seq($._expression, '...'),
    nom_argument: ($) => seq($.nom, $._expression),

    named_argument: ($) => seq(field('name', $.identifier), ':', field('value', $._expression)),

    _primary: ($) => choice(
      $.float,
      $.integer,
      $.byte,
      $.boolean,
      $.string,
      $.char,
      $.identifier,
      $._blank,
      $._primitive_name,
      $.array_literal,
      $.new_expression,
      $.from_expression,
      $.parenthesized_expression,
      $.tuple_expression,
    ),

    _blank: ($) => alias('~', $.blank),

    _primitive_name: ($) => alias(choice(...PRIMITIVE_TYPES), $.primitive_type),

    parenthesized_expression: ($) => seq('(', $._expression, ')'),

    tuple_expression: ($) => seq('(', $._expression, ',', commaSep1($._expression), ')'),

    array_literal: ($) => seq('[', commaSep($.array_element), ']'),

    array_element: ($) => seq($._expression, optional(seq(';', field('count', $._expression)))),

    new_expression: (_) => seq('new', '(', ')'),

    from_expression: ($) => seq('from', '(', $.array_literal, ')'),

    scoped_identifier: ($) => seq(field('namespace', $.identifier), '.', field('name', $.identifier)),

    // ---- literals -----------------------------------------------------------------

    boolean: (_) => choice('true', 'false'),

    integer: (_) => token(choice(
      /0[xX][0-9a-fA-F_]+/,
      /0[bB][01_]+/,
      /0[oO][0-7_]+/,
      /\d[\d_]*/,
    )),

    float: (_) => token(prec(1, choice(
      /\d[\d_]*\.[\d_]+([eE][+-]?[\d_]+)?/,
      /\d[\d_]*[eE][+-]?[\d_]+/,
    ))),

    char: (_) => token(seq('\'', repeat(choice(/[^'\\\n]/, /\\./)), '\'')),

    byte: (_) => token(prec(2, seq('a\'', repeat(choice(/[^'\\\n]/, /\\./)), '\''))),

    string: ($) => seq(
      '"',
      repeat(choice($.string_content, $.escape_sequence, $.interpolation)),
      token.immediate('"'),
    ),

    string_content: (_) => token.immediate(prec(1, /[^"\\{]+/)),

    escape_sequence: (_) => token.immediate(prec(1, choice(
      /\\x[0-9a-fA-F]{2}/,
      /\\u[0-9a-fA-F]{4}/,
      /\\[^\n]/,
    ))),

    interpolation: ($) => seq(token.immediate('{'), optional($._expression), '}'),

    comment: (_) => token(choice(
      /#/,
      /#[^#\n][^\n]*/,
      /##/,
      /##[^:\n][^\n]*/,
    )),

    identifier: (_) => /[a-zA-Z_][a-zA-Z0-9_]*/,

  },
});
