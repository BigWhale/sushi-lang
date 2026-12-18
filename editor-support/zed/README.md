# Sushi Language Support for Zed

This extension adds the Sushi language (`.sushi` files) to the Zed editor.

## Features

- Syntax highlighting from a Tree-sitter grammar (`../tree-sitter-sushi/`).
- Bracket matching, and auto-close of brackets and quotes.
- Automatic indentation after a line that ends with `:` or `->`.
- An outline of the file: functions, structs, enums, error types, perks, extensions,
  constants and FFI blocks.
- Vim text objects for functions (`af`, `if`), type declarations (`ac`, `ic`) and comments.
- Comment toggling with `# `.

## Files

| File | Purpose |
|---|---|
| `extension.toml` | The manifest. It names the grammar and the commit to load it from. |
| `languages/sushi/config.toml` | The language settings: file suffix, comments, brackets, indentation. |
| `languages/sushi/highlights.scm` | The highlight query. |
| `languages/sushi/brackets.scm` | The bracket pairs. |
| `languages/sushi/indents.scm` | The indentation rules. |
| `languages/sushi/outline.scm` | The outline items. |
| `languages/sushi/textobjects.scm` | The text objects. |
| `languages/sushi/overrides.scm` | The string and comment scopes. |

Zed applies the last pattern that matches a node. Thus, in `highlights.scm` the general
patterns are first and the specific patterns are after them. The grammar has a copy of
this file (`../tree-sitter-sushi/queries/highlights.scm`). After a change, copy the file
again; the parse gate fails when the two files are different.

## How Zed loads the grammar

Zed does not use a compiled grammar from this directory. It reads the `[grammars.sushi]`
table of `extension.toml`, gets the commit `rev` from the repository `repository`, and
compiles `src/parser.c` and `src/scanner.c` in the directory `path` to WebAssembly. Zed
gets the WASI SDK for this compile itself. Thus:

- The commit `rev` must contain the grammar.
- The generated files `src/parser.c`, `src/grammar.json`, `src/node-types.json` and
  `src/tree_sitter/` are in the repository. Run `tree-sitter generate` again and commit
  them after each change to `grammar.js`.

After a change to the grammar, set `rev` to a commit that contains the change. The commit
can be on the branch of the pull request: GitHub keeps such a commit after a squash merge.

## Install as a dev extension

### After the merge (GitHub)

1. Make sure that `rev` in `extension.toml` is a commit that contains the current grammar.
2. In Zed, open the command palette and run `zed: install dev extension`.
3. Select the directory `editor-support/zed` of your checkout.
4. Open a `.sushi` file. The language selector in the status bar shows `Sushi`.

### Before the merge (local repository)

Zed gets the grammar with `git fetch`, so it can also read a local repository.

1. Commit the grammar on your branch, and get the commit SHA:

   ```bash
   git rev-parse HEAD
   ```

2. In `extension.toml`, change the `[grammars.sushi]` table temporarily. Use the absolute
   path of the main checkout (the directory that holds `.git`):

   ```toml
   [grammars.sushi]
   repository = "file:///absolute/path/to/sushi"
   rev = "<the SHA from step 1>"
   path = "editor-support/tree-sitter-sushi"
   ```

3. In Zed, run `zed: install dev extension` and select `editor-support/zed`.
4. Open a `.sushi` file.
5. Do not commit the temporary `repository` and `rev` values.

After a change to the grammar, make a new commit, set `rev` to it, and run
`zed: rebuild dev extension` (or install the dev extension again).

### Troubleshooting

- Run `zed: open log` to see the compile output of the grammar.
- Start Zed with `zed --foreground` from a terminal to see more log output.
- If the compile fails, make sure that `rev` is a commit that contains
  `editor-support/tree-sitter-sushi/src/parser.c`.

## License

MIT
