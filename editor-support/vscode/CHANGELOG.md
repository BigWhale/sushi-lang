# Change Log

All notable changes to the Sushi language extension are recorded in this file.

## [Unreleased]

### Added
- The Sushi Lang icon: the file icon of `.sushi` files (`icon.png`) and the icon of the extension (`icon-tile.png`)
- Documentation block highlighting (`##: ... :##`) with `- Parameter`, `- Returns`, `- Errors`, and `- Example` tags
- Char literal highlighting (`'x'`) and updated string escapes (`\0`, `\'`, `\{`, `\}`, `\xNN`, `\uNNNN`)
- Byte literal highlighting (`a'x'` and its escapes)
- Hex (`0x`), binary (`0b`), octal (`0o`), underscore-grouped, and exponent-only (`1e10`) numeric literals
- Keywords and modifiers: `var`, `perk`, `with`, `static`, `opaque`, `unsafe`, `external`, `link`, `because`, `dont_panic`, `expand`, `assert`, `xor`, `peek`, `poke`, `nom`, `self`, `Self`
- Primitive and built-in types: `char`, `ptr`, `!` (never return), `Maybe`, `Own`, `List`, `HashMap`, predefined perks (`Drop`, `Clone`, `Hashable`, `Eq`, `Ord`, `Display`), and core error enums
- Operators and punctuation: `??`, `...`, `..=`, `..`, `&&`, `||`, `^^`, `!`, `~`, `@`, `;`
- Import path highlighting (`use <io/fs>`, `use <lib/...>`, `as alias`, `public use`)
- Tuple index highlighting (`.0`, `.0.1`) and generic declaration/call support (`@(...)`)

### Fixed
- Operator precedence (`==` before `=`, `->` before `-`, `...` before `..=` and `..`)
- Declaration rules now run before keyword rules so `fn`, `struct`, `enum`, `error`, `perk`, and `static` names highlight properly
- Method calls named `.extend()` and `.new()` no longer highlight as keywords
- Blank type `~` now highlights without broken word boundaries
- Removed the broken `#array-types` rule that highlighted array indexing (`arr[0]`) as a type
- Added single-quote auto-closing in `language-configuration.json`

## [0.1.0] - 2025-10-03

### Added
- Initial release
- Syntax highlighting for Sushi language
- Support for keywords, types, operators
- String interpolation highlighting
- Comment support
- Auto-closing brackets and quotes
- Indentation rules
- Bracket matching
