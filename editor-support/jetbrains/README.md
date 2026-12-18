# Sushi Language TextMate Bundle for JetBrains IDEs

TextMate bundle for syntax highlighting of the Sushi programming language in JetBrains IDEs (IntelliJ IDEA, PyCharm, WebStorm, CLion, and others).

## Features

- **Syntax Highlighting**:
  - Documentation blocks (`##: ... :##`) and `#` line comments
  - Keywords, visibility, ownership modes (`peek`, `poke`, `nom`), FFI, and `dont_panic`
  - Primitive types (`i8`-`i64`, `u8`-`u64`, `f32`, `f64`, `bool`, `char`, `string`, `ptr`, `~`, `!`), generics (`@(...)`), `Self`, and perks
  - Numeric literals (decimal, `0x`, `0b`, `0o`, underscores, floats), `'x'` chars, `a'x'` bytes, and interpolated strings
  - All operators (`??`, `:=`, `->`, `...`, `..=`, `..`, logical, bitwise, comparison, arithmetic)
- **Editor Features**:
  - File type recognition (`.sushi` files)
  - Comment toggling and bracket matching through JetBrains TextMate support

## Installation

### Prerequisites

Enable the TextMate Bundles plugin in your JetBrains IDE.

### Steps

1. Copy `Sushi.tmbundle` to your JetBrains IDE TextMate directory:

   **macOS:**
   ```bash
   mkdir -p ~/Library/Application\ Support/JetBrains/IntelliJIdea2024.1/textmate/
   cp -r Sushi.tmbundle ~/Library/Application\ Support/JetBrains/IntelliJIdea2024.1/textmate/
   ```

   **Linux:**
   ```bash
   mkdir -p ~/.config/JetBrains/IntelliJIdea2024.1/textmate/
   cp -r Sushi.tmbundle ~/.config/JetBrains/IntelliJIdea2024.1/textmate/
   ```

   **Windows:**
   Copy `Sushi.tmbundle` to `%APPDATA%\JetBrains\IntelliJIdea2024.1\textmate\`.

   Adjust the IDE name and version directory to match your installation.

2. Restart the IDE.
3. Open a `.sushi` file to confirm syntax highlighting.

### Alternative: Manual Configuration

1. Open **Settings/Preferences** -> **Editor** -> **TextMate Bundles**.
2. Click the **+** button.
3. Select the `Sushi.tmbundle` directory.
4. Apply the changes and restart the IDE.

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

## Bundle Structure

```text
Sushi.tmbundle/
├── info.plist
└── Syntaxes/
    └── Sushi.tmLanguage
```

## File Icon

A TextMate bundle has no field for a file icon, so this bundle cannot set one. The IDE
shows its default icon for a `.sushi` file.

## License

MIT

## Contributing

Submit bug reports and pull requests at https://github.com/BigWhale/sushi-lang.
