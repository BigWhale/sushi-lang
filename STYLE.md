# Sushi Language Style Guide (SSG)

This document defines the coding conventions for Sushi source code.

## Naming Conventions

### Identifiers

| Category | Convention | Examples |
|---|---|---|
| Functions | `snake_case` | `parse_expr`, `load_file`, `calculate_hash` |
| Variables | `snake_case` | `user_count`, `file_path`, `is_valid` |
| Unit variables (`var`) | `snake_case` | `next_id`, `active_count` |
| Parameters | `snake_case` | `input_string`, `max_retries`, `buffer_size` |
| Methods and statics | `snake_case` | `.to_str()`, `.iter()`, `.split_at()`, `List.new()` |
| Namespace aliases | `snake_case` (short) | `geo`, `fs`, `net`, `str` |
| Structs | `PascalCase` | `HttpServer`, `UserProfile`, `ServerConfig` |
| Enums | `PascalCase` | `TokenType`, `FileMode`, `ResponseStatus` |
| Error types (`error`) | `PascalCase` (`*Error`) | `ParseError`, `FileError`, `IoError` |
| Enum and error variants | `PascalCase` | `Result.Ok`, `Maybe.None`, `FileError.NotFound` |
| Perks | `PascalCase` | `Named`, `Reader`, `Hashable`, `Default` |
| Type parameters | Single uppercase | `T`, `U`, `K`, `V`, `E`, `R`, `W` |
| Constants (`const`) | `SCREAMING_SNAKE_CASE` | `MAX_SIZE`, `DEFAULT_PORT`, `BUFFER_LENGTH` |

### Examples

**Functions and variables:**
```sushi
fn calculate_total_cost(i32 item_count, f64 unit_price) f64:
    let f64 subtotal = (item_count as f64) * unit_price
    let f64 tax_rate = 0.08
    return subtotal * (1.0 + tax_rate)
```

**Structs, enums, and error types:**
```sushi
struct UserProfile:
    string user_name
    i32 age_years
    bool is_active

enum ResponseStatus:
    Success(i32)
    NotFound
    ServerError(string)

error ParseError:
    Empty
    InvalidToken(i64)
```

**Constants and unit variables:**
```sushi
const i32 MAX_BUFFER_SIZE = 4_096
const string DEFAULT_CONFIG_PATH = "/etc/sushi.conf"
const f64 PI = 3.14159265359

var i64 next_request_id = 0
```

**Extension methods and static methods:**
```sushi
extend i32[] calculate_sum() i32:
    let i32 total = 0
    foreach(n in self.iter()):
        total := total + n
    return total

extend UserProfile static guest() UserProfile:
    return UserProfile("guest", 0, false)
```

## Special Cases

### Boolean Variables

Start boolean names with a verb for clarity:

```sushi
# Good
let bool is_valid = true
let bool has_errors = false
let bool can_retry = true
let bool should_continue = false

# Avoid
let bool valid = true
let bool errors = false
```

### Acronyms and Initialisms

Write acronyms as normal words. Use lowercase in `snake_case`, and capitalize only the first letter in `PascalCase`:

```sushi
# Good - Functions and variables
fn parse_http_request(string raw) ~ | StdError:
    return Result.Ok(~)
fn decode_utf8_string(u8[] data) string | Utf8Error:
    return string.from_bytes(nom data.clone())
let string json_data = "{}"
let i64 html_length = 100

# Good - Types
struct HttpServer:
    i32 port
struct JsonParser:
    string source
struct Utf8Decoder:
    i64 offset

# Avoid
fn parse_HTTP_request() ~
struct HTTPServer
struct JSONParser
```

### Case-Insensitive Functions

Give a case-insensitive function the name of its case-sensitive twin with a leading `i`. Do not use `_ignore_case` or `_nocase`:

```sushi
# Good
s.ieq("sushi")

# Avoid
s.eq_ignore_case("sushi")
s.eq_nocase("sushi")
```

### Constructors and Free Functions

- Use a static method named `new` for a function that constructs and allocates a value (`List.new()`, `BufReader.new(nom f, 8_192)`).
- Use `from_*` statics for alternative constructors (`Duration.from_secs(5)`, `string.from_bytes(nom buf)`).
- Use a verb-named free function for an operation that opens, connects, parses, or decodes (`open`, `connect`, `parse_ip`). Do not repeat the module name as a prefix when the module namespace separates the names.

### Numbers in Identifiers

Keep letters after numbers lowercase as part of the word:

```sushi
# Good
fn base64_encode(u8[] data) string
fn utf8_decode(u8[] data) string
struct Vec3d
const i32 MAX_IPV4_LENGTH = 15

# Avoid
fn base64Encode(u8[] data) string
struct Vec3D
```

### Underscores for Readability

Use underscores to show clear word boundaries:

```sushi
# Good
fn calculate_hash_value(string input) u64
let string config_file_path = "/etc/config"
struct UserAccountSettings

# Avoid
fn calculatehashvalue(string input) u64
let string configfilepath = "/etc/config"
struct Useraccountsettings
```

## File Naming

### Source Files

Use `snake_case` with the `.sushi` extension:

```text
http_server.sushi
utf8_string_utils.sushi
config_parser.sushi
```

### Test Files

Start test file names with the prefix that matches the expected exit code:

- `test_` - Compiles without warnings or errors (exit code 0).
- `test_warn_` - Compiles with warnings (exit code 1).
- `test_err_` - Fails compilation with errors (exit code 2).

```text
test_basic_arithmetic.sushi
test_err_division_by_zero.sushi
test_warn_unused_variable.sushi
```

## Code Organization

### Unit Layout

Place items in a `.sushi` unit in this order:

1. Unit documentation block (`##: ... :##`), above every `use` statement.
2. Imports (`use <...>`, `use <lib/...>`, `use "..."`, and `public use`).
3. Constants (`const`) and unit variables (`var`).
4. Types (`struct`, `enum`, `error`, `perk`).
5. Implementations and extensions (`extend`).
6. Functions (`fn`), with `main` last in executable units.

```sushi
##:
config -- application settings and loader.
:##

use <io/fs>
use <io/path> as path

const i32 DEFAULT_PORT = 8_080

public struct ServerConfig:
    string host
    i32 port

public fn load_default() ServerConfig:
    return ServerConfig("localhost", DEFAULT_PORT)
```

### Visibility and Imports

Declarations are private by default. Mark only the public API with `public`:

- Use `public opaque struct` in bundled stdlib modules when callers must not construct or mutate fields directly.
- Use `use "..." as alias` when two modules share names or when qualification improves clarity.
- Use `public use` only to re-export types that appear in your public API.
- Do not add `public` to a perk implementation (`extend T with P:`) or an error conversion (`extend A as B:`). Both follow the visibility of their target type.

### Constants vs Unit Variables

Prefer `const` for fixed values. Use `var` only when the unit requires mutable storage with an address. A `var` can never be moved out of when its type owns a resource.

### Struct Field Ordering

Order struct fields clearly:

1. Simple scalar fields before owning or composite fields.
2. Related fields grouped together.
3. Larger scalar fields first when alignment matters.

```sushi
struct ServerConfig:
    i64 timeout_ms
    i32 port
    i32 max_connections
    bool enable_logging

    string host_name
    string[] allowed_origins
```

### Function Parameter Ordering

1. Receiver mode first (`self`, `poke self`, `nom self`), when applicable.
2. Primary data parameters next.
3. Options and configuration parameters after data.
4. Mutable reference outputs (`poke`) last, when applicable.

```sushi
# Good
fn process_data(string input, i64 max_length, bool verbose) string:
    return input

# Avoid
fn process_data(bool verbose, i64 max_length, string input) string:
    return input
```

## Formatting

### Indentation

Use **4 spaces** per indentation level. Do not use tabs:

```sushi
fn clamp_positive(i32 x) i32:
    if (x > 5):
        println("Greater than 5")
        return x
    return 0
```

### Line Length

- **Code:** Maximum 120 characters per line. Break long signatures and calls across lines.
- **Comments and documentation blocks:** Maximum 78 characters per line.

```sushi
# Good - broken at parameter boundaries
fn create_detailed_user_profile(
    string user_name,
    string email_address,
    i32 age,
    bool is_admin,
    bool email_verified
) UserProfile:
    return UserProfile(
        user_name: user_name,
        email_address: email_address,
        age: age,
        is_admin: is_admin,
        email_verified: email_verified
    )
```

### Blank Lines

- Put one blank line between top-level declarations.
- Do not put blank lines at the start or end of a function body or block.
- Do not put a blank line or a `#` comment between a `##: ... :##` documentation block and its declaration. A blank line or `#` comment breaks attachment.

```sushi
struct Point:
    i32 x
    i32 y

struct Rectangle:
    Point top_left
    Point bottom_right

fn calculate_area(Rectangle rect) i32:
    let i32 width = rect.bottom_right.x - rect.top_left.x
    let i32 height = rect.bottom_right.y - rect.top_left.y
    return width * height

fn calculate_perimeter(Rectangle rect) i32:
    let i32 width = rect.bottom_right.x - rect.top_left.x
    let i32 height = rect.bottom_right.y - rect.top_left.y
    return 2 * (width + height)
```

### Trailing Newlines

End every `.sushi` file with a single trailing newline.

## Documentation Blocks and Comments

### Documentation Blocks (`##: ... :##`)

Use `##: ... :##` blocks to document units, structs, fields, enums, variants, errors, perks, methods, and functions. The compiler parses documentation blocks and checks their tags against the declaration signature.

Use the checked Markdown tags:

- `- Parameter <name>:` describes one parameter.
- `- Returns:` describes the success value `T` (omit for `~` functions).
- `- Errors:` describes when the error arm `E` occurs (for `| E` functions).
- `- Example:` introduces a fenced ` ```sushi ` code block.

```sushi
##: The answer to life, the universe, and everything. :##
const i32 ANSWER = 42

##:
Divides two integers.

- Parameter a: The dividend.
- Parameter b: The divisor.
- Returns: The integer quotient.
- Errors: `MathError.DivisionByZero` when `b` is zero.
:##
public fn divide(i32 a, i32 b) i32 | MathError:
    if (b == 0):
        return Result.Err(MathError.DivisionByZero)
    return Result.Ok(a / b)
```

Place a documentation block directly above its declaration, or as the first item in a function body. Do not put both on the same declaration. Check completeness with `sushic --warn-missing-docs`.

### Line Comments (`#`)

Use `#` comments sparsely. Explain *why* a non-obvious decision is necessary, not *what* the code does. Do not use `#` comments as API documentation.

```sushi
# Use floor division so negative offsets stay inside the bucket range.
let i64 bucket = offset.div_floor(BUCKET_SIZE)
```

## Language Conventions

### Error Channel and Error Types

The error channel (`| E`) is opt-in:

- Write a **channel function** (`fn f(...) T | E:`) for any operation that can fail, or any public API that might fail later. Spell `return Result.Ok(...)` and `return Result.Err(...)` explicitly. For `~ | E`, end with `return Result.Ok(~)`.
- Write a **bare function** (`fn f(...) T:`) for total operations that cannot fail (pure math, formatting, constructors). Return the value directly (`return x`). A bare `~` function needs no trailing `return`.
- Declare error enums with `error`, not `enum`.
- Declare conversions with `extend SourceError as TargetError:` in the unit that defines `TargetError`. Then `??` converts errors automatically without a manual `match`.
- Propagate `Result` with `??`. Convert a `Maybe` to an error first with `m.or_err(nom err)??`, or handle it with `.realise(default)` or `match`.
- Mark functions that never return with `!` (`fn fail(string msg) !:`).

```sushi
error ParseError:
    Empty

error AppError:
    Parse(ParseError)

extend ParseError as AppError:
    return AppError.Parse(self)

fn parse_count(string raw) i32 | ParseError:
    if (raw == ""):
        return Result.Err(ParseError.Empty)
    return Result.Ok(raw.len() as i32)

fn run_job(string raw) i32 | AppError:
    let i32 count = parse_count(raw)??
    return Result.Ok(count)
```

### Ownership and Parameter Modes

Sushi borrows parameters by default. Mark parameter modes at both the declaration and the call site:

| Declaration | Call site | Meaning |
|---|---|---|
| `fn f(string s)` | `f(s)` | Read-only borrow (default). Caller keeps ownership. |
| `fn f(peek string s)` | `f(peek s)` | Explicit read-only reference. |
| `fn f(poke string s)` | `f(poke s)` | Exclusive read-write reference. |
| `fn f(nom string s)` | `f(nom s)` | Ownership moves to callee. |

- Prefer the default borrow over `nom` when the callee only reads the value.
- Use `poke self` when a method mutates its receiver, and `nom self` when a method consumes its receiver (such as `close()` or `finish()`).
- Avoid unnecessary `.clone()` calls. For handles that own OS resources (`File`, `TcpListener`), use `.share()` instead of `.clone()`.

```sushi
extend Counter increment(poke self) ~:
    self.value := self.value + 1

fn consume_label(nom string label) ~:
    println(label)
```

### Generics and Perks

Use `@(...)` for all generic type parameters and explicit call-site type arguments:

- Declare extension type parameters directly after `extend`: `extend@(T: Clone) Box@(T) duplicate() Box@(T):`.
- Use `Self` inside `perk` definitions and `extend T with P:` implementations to refer to the implementing type.
- Use superperks (`perk Loud: Named:`) and nominal bundles (`perk Key: Hashable + Eq`) to compose contracts.
- Put shared derived logic in default perk method bodies so implementors only write the required methods.
- Use header-only implementations (`extend Point with Key`) for bundles and for perks whose methods all have defaults.
- Rely on predefined perks (`Drop`, `Clone`, `Hashable`, `Eq`, `Ord`, `Display`) instead of inventing duplicate contracts.

```sushi
perk Named:
    fn name() string

perk Tagged: Named:
    static fn tag_prefix() string
    fn label() string:
        return "{Self.tag_prefix()}:{self.name()}"

struct Item:
    string title

extend Item with Named:
    fn name() string:
        return self.title.clone()

extend Item with Tagged:
    static fn tag_prefix() string:
        return "item"
```

### Struct Construction

Sushi supports positional and named struct construction (all-or-nothing per call):

- Use **positional construction** for small structs (1-3 fields) whose field types are clear (`Point(10, 20)`).
- Use **named construction** for structs with 4 or more fields, or with adjacent fields of the same type (especially `bool`). Put one field per line for large structs.

```sushi
struct ServerConfig:
    string host
    i32 port
    bool use_ssl
    bool enable_cache
    i64 timeout_ms

# Good
let ServerConfig config = ServerConfig(
    host: "localhost",
    port: 8_080,
    use_ssl: false,
    enable_cache: true,
    timeout_ms: 5_000
)

# Avoid
let ServerConfig config = ServerConfig("localhost", 8_080, false, true, 5_000)
```

### Tuples

Use a tuple `(A, B)` when a function returns two tightly coupled values (for example `divmod`, `split_once`, or `accept`). Destructure tuples immediately with `let` or `foreach`:

```sushi
let (i32 quotient, i32 remainder) = 17.divmod(5)
```

Use a named `struct` instead of a tuple when there are 3 or more fields or when field names add clarity.

### Closures and Lambdas

Function types are bare (`fn(T) -> V`) unless they declare an error channel (`fn(T) -> V | E`). A lambda takes its channel from its annotation or expected type:

- In a **bare** function type (`fn(T) -> V`), an expression-body lambda `|x| e` desugars to `return e`.
- In a **channel** function type (`fn(T) -> V | E`), an expression-body lambda `|x| e` desugars to `return Result.Ok(e)`. Every fallible call inside that expression body must unwrap with `??` at the call site.
- Use a block-body lambda (`|x|:`) when the logic needs more than one statement or explicit `Result.Err(...)` returns.

```sushi
# Good - bare lambda
let fn(i32) -> i32 doubled = |i32 x| x * 2

# Good - channel lambda: unwrap each fallible call with ??
let fn(string) -> i32 | ParseError parsed = |string s| parse_count(s)??
```

### Pattern Matching

The compiler checks exhaustiveness and rejects unreachable arms.

- Omit empty parentheses on unit enum variants (`Status.Pending`, not `Status.Pending()`).
- Combine identical arms with `|` alternatives (`0 | 1 ->`) and use range patterns (`'a'..='z' ->`, `0..=9 ->`) for contiguous values.
- Use single-line arms for one simple statement or expression. Use multi-line blocks for multiple statements.
- Use `nom` bindings (`Result.Ok(nom buf)`) when taking ownership out of an owned scrutinee or `match nom value:`.

```sushi
enum Status:
    Active
    Inactive
    Pending

fn handle_status(Status status) ~:
    match status:
        Status.Active -> println("Active")
        Status.Inactive | Status.Pending ->
            println("Not active")
            println("Waiting")
```

### Iteration, Ranges, and Slices

- Prefer `foreach` over manual index loops: `foreach(i in 0..10):`, `foreach(i in (0..10).rev()):`, `foreach(item in xs.iter()):`.
- Use `_` to discard an unused loop binder: `foreach(_ in 0..retries):`.
- Use `??` on the binder for fallible iterators: `foreach(line?? in reader.lines()):`.
- Use slices (`data[a..b]`, `data[a..]`) for borrowed views without allocation.
- Lengths, counts, and indices are `i64`.

### Literals

- Use underscores to group digits in large literals: `1_000_000`, `0xDEAD_BEEF`, `0b1010_0101`, `0o755`.
- Use `"..."` for UTF-8 strings with `{expr}` interpolation (`"Mostly Harmless"`).
- Use `'x'` for a single Unicode scalar `char`.
- Use `a'x'` for a single ASCII `u8` byte literal.

### Variadics and Bloom

Prefer a native variadic `...T` parameter when callers normally pass inline items, so callers do not need `from([...])`:

```sushi
fn log_all(string prefix, ...i32 values) ~:
    foreach(v in values.iter()):
        println("{prefix}: {v}")

fn demo() ~:
    log_all("val", 10, 20, 30)
```

When a caller already holds an array variable, forward it with a bloom (`arr...`):

```sushi
let string[] argv = from(["--version"])
let ProcessOutput out = run("clang", argv...)??
```

A bloom lends the array variable to the callee. The caller keeps ownership and can read the array after the call. The bloom must be a plain array variable and the sole trailing argument.

### Unsafe FFI and `dont_panic`

- Keep `unsafe external` blocks small and private. Wrap C calls in safe Sushi functions that validate inputs and convert errors.
- Always write a concrete `because "..."` justification on every `unsafe external` block and every `dont_panic` body (compiled with `--dont-panic`). State *why* the safety or bounds invariant holds.

```sushi
unsafe external "C" link "z" as zlib because "CRC-32 checksum via system zlib":
    fn crc32(u64 crc, string buf, u32 len) u64 = "crc32"
```

## Examples

### Good Style

```sushi
##:
retry -- connection helper with bounded retries.
:##

const i32 MAX_RETRIES = 3

public struct ConnectionConfig:
    i32 port_number
    i32 max_retries
    bool use_encryption
    string host_name

public error ConnectionError:
    Timeout
    Refused
    InvalidHost(string)

##:
Connects to the configured host with retries.

- Parameter config: Target host and retry settings.
- Returns: `true` if a connection succeeded, `false` if all retries failed.
:##
public fn connect_to_server(ConnectionConfig config) bool:
    foreach(_ in 0..config.max_retries):
        match attempt_connection(config):
            Result.Ok(_) -> return true
            Result.Err(_) -> continue
    return false

fn attempt_connection(ConnectionConfig config) ~ | ConnectionError:
    println("Connecting to {config.host_name}:{config.port_number}")
    return Result.Ok(~)
```

### Style to Avoid

```sushi
# BAD: Mixed naming conventions, undocumented public API, unused magic numbers
const i32 maxRetries = 3

struct connectionConfig:
    string hostName
    i32 PortNumber

enum connection_error:
    timeout
    Refused

fn ConnectToServer(connectionConfig cfg) bool:
    let i32 retryCount = 0
    return false
```

## Summary

1. Use `snake_case` for functions, variables, unit `var`s, parameters, methods, and namespace aliases.
2. Use `PascalCase` for structs, enums, error types, variants, and perks; use single uppercase letters for type parameters.
3. Use `SCREAMING_SNAKE_CASE` for `const` values.
4. Use 4 spaces for indentation and a single trailing newline at the end of every file.
5. Keep code lines at most 120 characters and comment or documentation lines at most 78 characters.
6. Document declarations with `##: ... :##` blocks and keep `#` comments sparse.
7. Write explicit `| E` channels for fallible functions, `error` for error types, and bare functions for total operations.
8. Borrow by default; mark `peek`, `poke`, and `nom` at both declaration and call sites.
