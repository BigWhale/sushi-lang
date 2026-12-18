/*
 * External scanner for the Sushi grammar.
 *
 * It gives the layout tokens of the Lark indenter (sushi_lang/internals/indenter.py):
 * NEWLINE at the end of a logical line, INDENT and DEDENT when the indentation changes.
 * A line that holds only a `#` comment does not change the indentation. A tab counts as
 * 8 columns. The scanner also reads a documentation block (`##: ... :##`) as one token,
 * because its inner lines have a free layout.
 */

#include "tree_sitter/alloc.h"
#include "tree_sitter/parser.h"

#include <stdint.h>
#include <string.h>

enum TokenType {
    NEWLINE,
    INDENT,
    DEDENT,
    DOC_BLOCK,
    ERROR_SENTINEL,
};

#define MAX_DEPTH 200
#define TAB_WIDTH 8

typedef struct {
    uint16_t depth;
    uint16_t indents[MAX_DEPTH];
} Scanner;

static inline void advance(TSLexer *lexer) { lexer->advance(lexer, false); }

static inline void skip(TSLexer *lexer) { lexer->advance(lexer, true); }

/* The lexer stands after `##:`. Read to the end of the block. A closer on the opening
 * line ends a one-line block; otherwise the block ends at the first line that starts
 * with `:##` after optional blanks. */
static bool finish_doc_block(TSLexer *lexer) {
    while (!lexer->eof(lexer) && lexer->lookahead != '\n') {
        if (lexer->lookahead == ':') {
            advance(lexer);
            if (lexer->lookahead == '#') {
                advance(lexer);
                if (lexer->lookahead == '#') {
                    advance(lexer);
                    return true;
                }
            }
            continue;
        }
        advance(lexer);
    }
    while (!lexer->eof(lexer)) {
        /* The lexer stands at a newline. */
        advance(lexer);
        while (lexer->lookahead == ' ' || lexer->lookahead == '\t') {
            advance(lexer);
        }
        if (lexer->lookahead == ':') {
            advance(lexer);
            if (lexer->lookahead == '#') {
                advance(lexer);
                if (lexer->lookahead == '#') {
                    advance(lexer);
                    return true;
                }
            }
        }
        while (!lexer->eof(lexer) && lexer->lookahead != '\n') {
            advance(lexer);
        }
    }
    return false;
}

bool tree_sitter_sushi_external_scanner_scan(void *payload, TSLexer *lexer, const bool *valid_symbols) {
    Scanner *scanner = (Scanner *)payload;

    /* All symbols are valid only in error recovery. Give no layout token there. */
    if (valid_symbols[ERROR_SENTINEL]) {
        return false;
    }

    lexer->mark_end(lexer);

    bool at_file_start = lexer->get_column(lexer) == 0;
    bool found_end_of_line = false;
    bool doc_block = false;
    uint32_t indent = 0;

    for (;;) {
        if (lexer->lookahead == '\n') {
            found_end_of_line = true;
            indent = 0;
            skip(lexer);
        } else if (lexer->lookahead == ' ') {
            indent++;
            skip(lexer);
        } else if (lexer->lookahead == '\t') {
            indent += TAB_WIDTH;
            skip(lexer);
        } else if (lexer->lookahead == '\r' || lexer->lookahead == '\f') {
            skip(lexer);
        } else if (lexer->eof(lexer)) {
            indent = 0;
            found_end_of_line = true;
            break;
        } else if (lexer->lookahead == '#') {
            advance(lexer);
            bool is_doc = false;
            if (lexer->lookahead == '#') {
                advance(lexer);
                if (lexer->lookahead == ':') {
                    advance(lexer);
                    is_doc = true;
                }
            }
            if (is_doc) {
                doc_block = true;
                break;
            }
            /* A comment after code on the same line: the internal lexer reads it. */
            if (!found_end_of_line) {
                return false;
            }
            /* A full-line comment: it does not count for the indentation. */
            while (!lexer->eof(lexer) && lexer->lookahead != '\n') {
                skip(lexer);
            }
        } else {
            break;
        }
    }

    if (found_end_of_line) {
        uint16_t current = scanner->depth > 0 ? scanner->indents[scanner->depth - 1] : 0;

        if (valid_symbols[INDENT] && indent > current && scanner->depth < MAX_DEPTH) {
            scanner->indents[scanner->depth++] = (uint16_t)indent;
            lexer->result_symbol = INDENT;
            return true;
        }

        if (valid_symbols[DEDENT] && indent < current && scanner->depth > 0) {
            scanner->depth--;
            lexer->result_symbol = DEDENT;
            return true;
        }

        if (valid_symbols[NEWLINE]) {
            lexer->result_symbol = NEWLINE;
            return true;
        }
    }

    if (doc_block && valid_symbols[DOC_BLOCK] && (found_end_of_line || at_file_start)) {
        if (finish_doc_block(lexer)) {
            lexer->mark_end(lexer);
            lexer->result_symbol = DOC_BLOCK;
            return true;
        }
    }

    return false;
}

void *tree_sitter_sushi_external_scanner_create(void) {
    Scanner *scanner = (Scanner *)ts_calloc(1, sizeof(Scanner));
    return scanner;
}

void tree_sitter_sushi_external_scanner_destroy(void *payload) { ts_free(payload); }

unsigned tree_sitter_sushi_external_scanner_serialize(void *payload, char *buffer) {
    Scanner *scanner = (Scanner *)payload;
    unsigned size = scanner->depth * sizeof(uint16_t);
    if (size + 1 > TREE_SITTER_SERIALIZATION_BUFFER_SIZE) {
        size = (TREE_SITTER_SERIALIZATION_BUFFER_SIZE - 1) / sizeof(uint16_t) * sizeof(uint16_t);
    }
    buffer[0] = (char)(size / sizeof(uint16_t));
    memcpy(buffer + 1, scanner->indents, size);
    return size + 1;
}

void tree_sitter_sushi_external_scanner_deserialize(void *payload, const char *buffer, unsigned length) {
    Scanner *scanner = (Scanner *)payload;
    scanner->depth = 0;
    if (length > 0) {
        uint16_t depth = (uint8_t)buffer[0];
        if (depth * sizeof(uint16_t) + 1 <= length) {
            memcpy(scanner->indents, buffer + 1, depth * sizeof(uint16_t));
            scanner->depth = depth;
        }
    }
}
