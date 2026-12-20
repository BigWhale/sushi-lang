# Process Control Module

[← Back to Standard Library](../../standard-library.md)

System process control and information functions.

## Import

```sushi
use <sys/process>
```

The import brings `ProcessError`, the error type of `run`, and `ProcessOutput`, the answer
of `run`: the bare names need it, and `use <sys/process> as proc` puts them behind the dot
(`proc.ProcessError.SpawnFailed`).
The module also re-exports `<io/error>`, so the import brings `FileError`, the error type
of `chdir` and `getcwd`.

## Overview

The process module gives the functions that control and read the state of the process. It
uses POSIX functions of the C library, so it works on macOS and on Linux.

The module is Sushi source (`sushi_stdlib/src_sushi/sys/process.sushi`). Its functions
call the C library through an `unsafe external` block.

## Functions

The signature lines give the parameter and return types. They are not Sushi
declarations: `exit`, `getpid` and `getuid` return a bare value, not a `Result`.

### getcwd

Get the current working directory.

```text
getcwd() Result@(string, FileError)
```

**Returns:**
- `Result.Ok(path)` with the absolute path of the working directory
- `Result.Err(e)` when the C library cannot give the path. The variant comes from `errno`
  (`FileError.from_errno` of `<io/error>`): `FileError.NotFound` when the working
  directory was removed, `FileError.PermissionDenied` when a part of the path cannot be
  read. The buffer has `PATH_MAX` bytes (`<sys/platform>`), and a longer path gives
  `FileError.Other`

**Example:**

```sushi
use <sys/process>

fn main() i32:
    match getcwd():
        Result.Ok(path) ->
            println("Current directory: {path}")
        Result.Err(_) ->
            println("Failed to get current directory")

    return 0
```

**Error propagation:**

```sushi
use <sys/process>

fn show_cwd() i32 | FileError:
    let string cwd = getcwd()??
    println("Working in: {cwd}")
    return Result.Ok(0)

fn main() i32:
    return show_cwd().realise(1)
```

### chdir

Change the current working directory.

```text
chdir(string path) Result@(~, FileError)
```

**Parameters:**
- `path` - Absolute or relative path to the new directory

**Returns:**
- `Result.Ok(~)` when the working directory changed
- `Result.Err(e)` when it did not change. The variant comes from `errno`
  (`FileError.from_errno` of `<io/error>`): `FileError.NotFound` when the path does not
  exist (ENOENT), `FileError.InvalidPath` when a part of the path is not a directory
  (ENOTDIR), `FileError.PermissionDenied` when the program cannot search the directory
  (EACCES)

**Example:**

```sushi
use <sys/process>

fn main() i32:
    match chdir("/tmp"):
        Result.Ok(_) ->
            println("Changed to /tmp")
        Result.Err(FileError.NotFound) ->
            println("No such directory")
        Result.Err(_) ->
            println("Failed to change directory")

    return 0
```

**Navigating directories:**

```sushi
use <sys/process>

fn navigate() i32 | FileError:
    # Save current directory
    let string original = getcwd()??

    # Change to a different directory
    chdir("/var/log")??
    println("Now in /var/log")
    let string current = getcwd()??
    println("Current: {current}")

    # Restore original directory (clone: original is read again right after)
    chdir(original.clone())??
    println("Restored to {original}")

    return Result.Ok(0)

fn main() i32:
    return navigate().realise(1)
```

### exit

Terminate the current process with an exit code.

```text
exit(i32 code) !
```

**Parameters:**
- `code` - Exit code to return to the parent process (0 for success, non-zero for error)

**Returns:**
- Never returns. The `!` marker says so ([the never-return design](../../design/never-return.md)).
  A call of `exit` ends the path: a function that returns a value can end with `exit(...)`
  and needs no `return` after it, and a statement after the call is
  [CE0140](../../error-catalog.md#ce0140). The call stands only as a statement: in a value
  position it is [CE0164](../../error-catalog.md#ce0164).
- The C library flushes the open streams, so the output that the program printed is
  written. No drop runs after the call: the system takes back the memory of the process.

**Example:**

```sushi
use <sys/process>

fn main() i32:
    let bool critical_error = true

    if (critical_error):
        println("Critical error occurred")
        exit(1)

    println("This line is never reached")
    return 0
```

**A helper that never returns:** a function marked `!` that ends with `exit` ends the
path where it is called, as `exit` does.

```sushi
use <sys/process>

fn fail(string msg) !:
    println("ERROR: {msg}")
    exit(1)

fn parse_level(string s) i32:
    match s:
        "low" -> return 1
        "high" -> return 2
        _ -> fail("unknown level '{s}'")

fn main() i32:
    println(parse_level("high"))
    return 0
```

**Exit codes convention:**

```sushi
use <sys/process>

const i32 EXIT_SUCCESS = 0
const i32 EXIT_FAILURE = 1
const i32 EXIT_INVALID_ARGS = 2
const i32 EXIT_CONFIG_ERROR = 3

fn main() i32:
    let bool config_loaded = false

    if (not config_loaded):
        println("ERROR: Configuration file not found")
        exit(EXIT_CONFIG_ERROR)

    # Normal execution continues...
    return EXIT_SUCCESS
```

### getpid

Get the process ID of the current process.

```text
getpid() i32
```

**Returns:**
- The process ID (always succeeds, never negative)

**Example:**

```sushi
use <sys/process>

fn main() i32:
    let i32 pid = getpid()
    println("Process ID: {pid}")
    return 0
```

**Logging with PID:**

```sushi
use <sys/process>

fn log_message(string message) ~:
    let i32 pid = getpid()
    println("[PID {pid}] {message}")

fn main() i32:
    log_message("Application starting")
    log_message("Processing data")
    log_message("Application finished")
    return 0
```

### getuid

Get the user ID of the current process.

```text
getuid() i32
```

**Returns:**
- The real user ID of the calling process (always succeeds, never negative)

**Example:**

```sushi
use <sys/process>

fn main() i32:
    let i32 uid = getuid()
    println("User ID: {uid}")

    if (uid == 0):
        println("Running as root")
    else:
        println("Running as unprivileged user")

    return 0
```

**Permission checking:**

```sushi
use <sys/process>

fn require_root() Result@(i32, StdError):
    let i32 uid = getuid()

    if (uid != 0):
        println("ERROR: This program must be run as root")
        exit(1)

    return Result.Ok(0)

fn main() i32:
    require_root().realise(1)

    println("Running with root privileges")
    # Perform privileged operations...

    return 0
```

### run

Spawn an external program by argv vector (PATH-searched, **no shell**), capturing its
standard output and standard error and returning its exit code.

```text
run(string cmd, ...string args) ProcessOutput | ProcessError
```

`args` is variadic: pass individual arguments directly (`run("echo", "hello")`), or forward an
already-built `string[]` with a [bloom](../../variadics.md#spread-forwarding-bloom) (`run("sh",
argv...)`) when the argument list is computed at runtime. A bloom lends the source array to the
call, and the caller keeps it.

**Parameters:**
- `cmd` - The program to run (searched on `PATH`, e.g. `"clang"`, `"echo"`)
- `args` - The argument vector passed to the program (not including `cmd` itself)

**Returns:**
- `Result.Ok(ProcessOutput)` if the program was spawned and ran to completion. A **non-zero
  exit code is still `Ok`** - it is a normal outcome the caller inspects, not an error. The
  `ProcessOutput` struct carries:
  - `exit_code` (`i32`) - the program's exit status
  - `stdout_text` (`string`) - everything the program wrote to standard output
  - `stderr_text` (`string`) - everything the program wrote to standard error
- `Result.Err(ProcessError.SpawnFailed)` if the program could not be started (e.g. command
  not found), or if a `tmpfile()` capture stream could not be opened
- `Result.Err(ProcessError.SignalReceived)` if the program was killed by a signal
- `Result.Err(ProcessError.InvalidUtf8(offset))` if the standard output or the standard
  error is not UTF-8; `offset` is the byte offset of the first bad sequence

`ProcessError` has these three variants and no other. A non-zero exit is not an error, so
there is no variant for it.

`e.text()` gives one stable line for a `ProcessError`. The text does not include the payload, so a caller can compare it. `ProcessError` implements `Display`: `"{e}"` and `println(e)` give the same text.

| Variant | `text()` |
|---|---|
| `SpawnFailed` | `program did not start` |
| `SignalReceived` | `stopped by a signal` |
| `InvalidUtf8(_)` | `output is not UTF-8` |

**How it works:** `run` starts the program with `posix_spawnp` and gives it the environment
of the current process. Two `tmpfile()` streams hold the standard output and the standard
error of the child, so a program with much output cannot block. `waitpid` waits for the
child; a wait that a signal stops (`EINTR`) is done again. Then `run` reads each stream
from the start, the standard output first. When the standard output is not UTF-8, `run` does
not read the standard error. A `tmpfile()` stream can always seek, so a failure of `fseek`, `ftell` or
`fread` stops the program with [`RE2026`](../../error-catalog.md#re2026).

Because arguments are passed as a real argv vector rather than through a shell, there is no
shell-quoting or injection surface. Field names are `stdout_text` / `stderr_text` (not
`stdout` / `stderr`, which are the console handles of `<io/fs>`).

**Example:**

```sushi
use <sys/process>
use <io/fs>

fn main() i32:
    match run("echo", "Mostly Harmless"):
        Result.Ok(out) ->
            println("exit={out.exit_code}")
            println(out.stdout_text)
        Result.Err(ProcessError.SpawnFailed) ->
            println("command not found")
        Result.Err(_) ->
            println("spawn error")

    return 0
```

**Driving a toolchain (reading a child's diagnostics):**

```sushi
use <sys/process>
use <io/fs>

fn compile_ir(string path) i32 | ProcessError:
    # An array element consumes its value, and `path` is a borrow: clone it (CE2411)
    let string[] argv = from([path.clone(), "-o", "out"])
    let ProcessOutput out = run("clang", argv...)??   # bloom: run borrows argv
    if (out.exit_code != 0):
        println("{out.stderr_text}")
    return Result.Ok(out.exit_code)
```

## Error Handling

Functions integrate with Sushi's error handling system:

### Result-returning functions

`getcwd()` and `chdir()` return `Result` types:

```sushi
use <sys/process>

# 1. Error propagation (??): the enclosing function carries the error type
fn enter_tmp() string | FileError:
    let string dir = getcwd()??
    chdir("/tmp")??
    return Result.Ok(dir)

fn main() i32:
    # 1. Propagation, handled at the boundary with .realise()
    let string dir = enter_tmp().realise("/unknown")
    println("Was in: {dir}")

    # 2. Pattern matching
    match getcwd():
        Result.Ok(path) ->
            println("CWD: {path}")
        Result.Err(_) ->
            println("Failed to get CWD")

    # 3. .realise() for a default value
    let string safe_cwd = getcwd().realise("/unknown")
    println("Safe CWD: {safe_cwd}")

    return 0
```

### Never-failing functions

`getpid()` and `getuid()` always succeed:

```sushi
use <sys/process>

fn main() i32:
    # No error handling needed
    let i32 pid = getpid()
    let i32 uid = getuid()

    println("PID: {pid}, UID: {uid}")
    return 0
```

### Never-returning functions

`exit()` never returns, so code after it is unreachable:

```sushi
use <sys/process>

fn main() i32:
    if (false):
        exit(1)
        # Compiler knows this is unreachable

    return 0
```

## Platform-Specific Behavior

The module calls the same POSIX functions on each platform: `getcwd()`, `chdir()`,
`getpid()`, `getuid()`, `exit()`, and for `run` the functions `posix_spawnp()`,
`waitpid()` and the `tmpfile()` streams. `PATH_MAX`, `EINTR`, the `fseek` whences, the size
of a pointer, the size of `posix_spawn_file_actions_t` and the errno numbers come from
`<sys/platform>`, one file for each platform.

### macOS (darwin)

- `PATH_MAX` is 1024 bytes

### Linux

- `PATH_MAX` is 4096 bytes

### Windows (not supported)

Windows support is not yet implemented. The module requires POSIX compatibility.

## Common Patterns

### Directory Navigation

Run an operation in another directory and always restore the original. `with_directory` takes
the operation as a **function value** (`fn() -> i32`) and calls through it — see
[First-Class Functions](../../first-class-functions.md).

```sushi
use <sys/process>

fn with_directory(string path, fn() -> i32 operation) i32 | FileError:
    # Save the current directory, then switch to the target
    let string original = getcwd()??
    chdir(path)??

    # Call through the operation function value, unwrapping its result
    let i32 result = operation()

    # Restore the original directory
    chdir(original)??

    return Result.Ok(result)

fn process_files() i32:
    println("Processing files in current directory")
    return 0

fn main() i32:
    match with_directory("/tmp", process_files):
        Result.Ok(code) ->
            println("Operation completed: {code}")
        Result.Err(_) ->
            println("Operation failed")

    return 0
```

### Process Information

```sushi
use <sys/process>

fn print_process_info() ~:
    let i32 pid = getpid()
    let i32 uid = getuid()
    let string cwd = getcwd().realise("/unknown")

    println("Process Information:")
    println("  PID: {pid}")
    println("  UID: {uid}")
    println("  CWD: {cwd}")


fn main() i32:
    print_process_info()
    return 0
```

### Graceful Exit

```sushi
use <sys/process>

fn cleanup() ~:
    println("Cleaning up resources...")

fn graceful_exit(i32 code) !:
    cleanup()
    println("Exiting with code {code}")
    exit(code)

fn main() i32:
    let bool failed = false

    if (failed):
        graceful_exit(1)

    println("Normal execution")
    return 0
```

## Security Considerations

### Directory Traversal

Always validate paths to prevent directory traversal attacks:

```sushi
use <sys/process>

fn safe_chdir(string path) ~ | FileError:
    # Validate path doesn't contain ../ components
    # Add your validation logic here

    chdir(path)??
    return Result.Ok(~)

fn main() i32:
    # Bad: User-controlled path without validation
    # chdir(user_input)

    # Good: Validated path
    match safe_chdir("/tmp"):
        Result.Ok(_) ->
            println("Changed directory safely")
        Result.Err(_) ->
            println("Invalid directory")

    return 0
```

### Privilege Checks

Always check privileges before performing sensitive operations:

```sushi
use <sys/process>

fn require_non_root() Result@(i32, StdError):
    let i32 uid = getuid()

    if (uid == 0):
        println("ERROR: Do not run this as root")
        exit(1)

    return Result.Ok(0)

fn main() i32:
    require_non_root().realise(1)
    println("Running as unprivileged user")
    return 0
```

### Exit Code Convention

Use standard exit codes for better shell integration:

```sushi
use <sys/process>

const i32 EXIT_SUCCESS = 0
const i32 EXIT_FAILURE = 1
const i32 EXIT_USAGE = 2       # Command line usage error
const i32 EXIT_DATAERR = 65    # Data format error
const i32 EXIT_NOINPUT = 66    # Cannot open input
const i32 EXIT_UNAVAILABLE = 69 # Service unavailable
const i32 EXIT_SOFTWARE = 70    # Internal software error
const i32 EXIT_IOERR = 74       # I/O error
const i32 EXIT_CONFIG = 78      # Configuration error

fn main() i32:
    # Use appropriate exit codes. `exit` ends the path, so no `return` follows it.
    exit(EXIT_CONFIG)
```

## Example: Simple File Processor

```sushi
use <sys/process>
use <io/fs>

fn process_directory(string dir_path) i32 | FileError:
    println("Processing directory: {dir_path}")

    # Save current location
    let string original_dir = getcwd()??

    # Change to target directory: a failure goes back as the FileError
    chdir(dir_path)??

    # Verify we're in the right place
    let string current = getcwd()??
    println("Working in: {current}")

    # Process files here...
    println("Processing files...")

    # Return to original directory
    chdir(original_dir)??

    return Result.Ok(0)

fn main() i32:
    let i32 pid = getpid()
    let i32 uid = getuid()

    println("File Processor [PID: {pid}, UID: {uid}]")

    # Don't run as root
    if (uid == 0):
        println("ERROR: Do not run as root")
        exit(1)

    # Process each directory (.realise maps a FileError to the failure code 1)
    let i32 result1 = process_directory("/tmp").realise(1)
    let i32 result2 = process_directory("/var/log").realise(1)

    if (result1 != 0 or result2 != 0):
        println("Some directories failed to process")
        exit(1)

    println("All directories processed successfully")
    return 0
```

## See Also

- [Standard Library Reference](../../standard-library.md) - Complete stdlib reference
- [Environment Variables](env.md) - Working with environment variables
- [Error Handling](../../error-handling.md) - Result and Maybe types
- [I/O Operations](../io/files.md) - File system operations
