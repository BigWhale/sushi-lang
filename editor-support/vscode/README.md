# Sushi Language Support for VS Code

Provides syntax highlighting for the Sushi programming language (`.sushi` files).

## Features

- **Syntax Highlighting**:
  - Documentation blocks (`##: ... :##`) and `#` line comments
  - Keywords, visibility, ownership modes (`peek`, `poke`, `nom`), FFI, and `dont_panic`
  - Primitive types (`i8`-`i64`, `u8`-`u64`, `f32`, `f64`, `bool`, `char`, `string`, `ptr`, `~`, `!`), generics (`@(...)`), `Self`, and perks
  - Numeric literals (decimal, `0x`, `0b`, `0o`, underscores, floats), `'x'` chars, `a'x'` bytes, and interpolated strings
  - All operators (`??`, `:=`, `->`, `...`, `..=`, `..`, logical, bitwise, comparison, arithmetic)
- **Editor Features**:
  - Auto-closing brackets and quotes (`"`, `'`)
  - Comment toggling
  - Bracket matching and indentation rules

## Installation

### From VSIX File

1. Build or download the `.vsix` file.
2. Open VS Code and open the Extensions view.
3. Open the `...` menu and select **Install from VSIX...**.
4. Select the `.vsix` file.

### Manual Installation

1. Copy this directory to your VS Code extensions directory:
   - **Windows**: `%USERPROFILE%\.vscode\extensions\sushi-lang-0.1.0`
   - **macOS/Linux**: `~/.vscode/extensions/sushi-lang-0.1.0`
2. Restart VS Code.

### Building from Source

```bash
npm install -g @vscode/vsce
cd editor-support/vscode
vsce package
```

## Example Code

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
    println("Mostly Harmless: {total.squared()}")
    return 0
```

## License

MIT

## Contributing

Submit bug reports and pull requests at https://github.com/BigWhale/sushi-lang.
