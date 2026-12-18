# Sushi Language Editor Support

This directory contains editor support for the Sushi programming language: TextMate
grammars, a Tree-sitter grammar, and a Zed extension.

## Available Editors

### [VS Code](./vscode/)

Syntax highlighting extension for Visual Studio Code.

**Quick Install:**
```bash
cd vscode
npm install -g @vscode/vsce
vsce package
```

Install the generated `.vsix` file in VS Code.

**Features:**
- Syntax highlighting for current Sushi syntax
- Auto-closing brackets and quotes (`"`, `'`)
- Comment toggling (`#`)
- String interpolation and documentation block highlighting
- Bracket matching and indentation rules

### [Zed](./zed/)

Zed extension with a Tree-sitter grammar ([`tree-sitter-sushi`](./tree-sitter-sushi/)).

**Quick Install:**

In Zed, run `zed: install dev extension` and select `editor-support/zed`. Zed gets the
grammar from the commit that `extension.toml` names. The steps for a local repository are
in [`zed/README.md`](./zed/README.md).

**Features:**
- Syntax highlighting from a full syntax tree
- Bracket matching, auto-close and comment toggling (`#`)
- Automatic indentation after `:` and `->`
- File outline (functions, types, perks, extensions, constants, FFI blocks)
- Vim text objects for functions, types and comments

### [JetBrains IDEs](./jetbrains/) (TextMate Bundle)

TextMate bundle for IntelliJ IDEA, PyCharm, WebStorm, CLion, and other JetBrains IDEs.

**Quick Install:**
```bash
# macOS
cp -r jetbrains/Sushi.tmbundle ~/Library/Application\ Support/JetBrains/IntelliJIdea2024.1/textmate/

# Linux
cp -r jetbrains/Sushi.tmbundle ~/.config/JetBrains/IntelliJIdea2024.1/textmate/
```

Restart your IDE after copying the bundle.

## Supported Language Features

The TextMate grammars highlight:

- **Documentation blocks and comments**: `##: ... :##` blocks (with `- Parameter`, `- Returns`, `- Errors`, and `- Example` tags) and `#` line comments
- **Keywords**: `fn`, `extend`, `with`, `let`, `const`, `var`, `struct`, `enum`, `error`, `perk`, `use`, `public`, `opaque`, `static`, `unsafe`, `external`, `link`, `because`, `dont_panic`, `if`, `elif`, `else`, `while`, `foreach`, `expand`, `in`, `match`, `break`, `continue`, `return`, `assert`, `print`, `println`, `new`, `from`, `as`, `and`, `or`, `xor`, `not`, `peek`, `poke`, `nom`
- **Types**: `i8`-`i64`, `u8`-`u64`, `f32`, `f64`, `bool`, `char`, `string`, `ptr`, `~`, `!`, `Self`, `Result`, `Maybe`, `Own`, `List`, `HashMap`, `Iterator`, predefined perks (`Drop`, `Clone`, `Hashable`, `Eq`, `Ord`, `Display`), and core error enums
- **Literals**: `true`, `false`, `self`, `_`, decimal/hex/binary/octal integers and floats with underscores, `'x'` char literals, `a'x'` byte literals, and `"..."` strings with `{expr}` interpolation and escapes
- **Operators and punctuation**: `??`, `:=`, `->`, `...`, `..=`, `..`, `==`, `!=`, `<`, `>`, `<=`, `>=`, `&&`, `||`, `^^`, `!`, `&`, `|`, `^`, `~`, `<<`, `>>`, `+`, `-`, `*`, `/`, `%`, `@`, `;`

## Example Sushi Code

```sushi
##: The maximum allowed item count. :##
const i32 MAX_SIZE = 100

struct Point:
    i32 x
    i32 y

fn add(i32 a, i32 b) i32:
    return a + b

extend i32 squared() i32:
    return self * self

fn main() i32:
    let i32 total = add(5, 10)
    let string message = "Mostly Harmless"
    if (total > 10):
        println("{message}: {total.squared()}")
    return 0
```

## Editor Comparison

| Feature | VS Code | JetBrains (TextMate) | Zed (Tree-sitter) |
|---|---|---|---|
| Syntax highlighting | Yes | Yes | Yes |
| Auto-closing brackets | Yes | Yes (IDE default) | Yes |
| Comment toggling | Yes | Yes (IDE default) | Yes |
| String interpolation | Yes | Yes | Yes |
| Documentation blocks | Yes | Yes | Yes |
| File outline | No | No | Yes |
| Syntax-aware indentation | No | No | Yes |
| Code completion | No | No | No |
| Go to definition | No | No | No |

> **Note**: No package has a language server. They do not give completion or navigation.

## License

MIT License.
