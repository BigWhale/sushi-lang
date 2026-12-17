# Net errors

[← Back to Standard Library](../../standard-library.md)

`NetError`: the error vocabulary every net module answers.

## Import

```sushi
use <net/error>
```

## Overview

`NetError` is an `error` declaration of this module, written in Sushi source
(`sushi_stdlib/src_sushi/net/error.sushi`). The import is what brings the bare name into a
unit, as for any public type of a module; `use <net/error> as ne` puts it behind the dot
instead (`ne.NetError.TimedOut`). When no unit of a program loads `<net/error>`, the
program does not know the name, and it can declare its own `NetError`. `<net/tcp>`,
`<net/udp>`, `<net/dns>` and `<net/ip>` re-export this module
(`docs/design/unit-namespaces.md`, section 8.1), so a unit that matches on their errors
needs no second import: `use <net/tcp>` alone brings `NetError`. `<net/url>` answers its
own `UrlError` and does not re-export this module.

```sushi
public error NetError:
    ConnectionRefused    ConnectionReset      TimedOut
    Closed               AddressInUse         AddressNotAvailable
    NetworkUnreachable   HostUnreachable      ResolveFailed
    PermissionDenied     TooManyOpen          InvalidAddress
    Interrupted          MessageTooLarge      Other
```

`e.text()` gives one stable line for a `NetError`. `NetError` implements `Display`: `"{e}"` and `println(e)` give the same text.

| Variant | `text()` |
|---|---|
| `ConnectionRefused` | `connection refused` |
| `ConnectionReset` | `connection reset` |
| `TimedOut` | `timed out` |
| `Closed` | `socket closed` |
| `AddressInUse` | `address in use` |
| `AddressNotAvailable` | `address not available` |
| `NetworkUnreachable` | `network unreachable` |
| `HostUnreachable` | `host unreachable` |
| `ResolveFailed` | `name lookup failed` |
| `PermissionDenied` | `permission denied` |
| `TooManyOpen` | `too many open files` |
| `InvalidAddress` | `invalid address` |
| `Interrupted` | `interrupted` |
| `MessageTooLarge` | `message too large` |
| `Other` | `other error` |

A variant is only ever appended, so that the order stays the same. `NetError.from_errno`
is the one map from an `errno` number to a variant; each wrapper of the C library in
`<net/socket>` calls it with the `errno` of the call that failed. The mapping is on the
[socket primitives](socket.md) page.

## Conversion into `IoError`

The io contracts answer `IoError`, so a `TcpStream` read or write turns its `NetError` into
an `IoError` through the conversion `NetError as IoError`. A conversion lives in the unit
that declares its TARGET, so this conversion is in `<io/error>`, not in this module; that
module imports `<net/error>` for the name. See
[I/O errors](../io/error.md#neterror-as-ioerror). This module declares the error type and
its `from_errno` map.

## Example

```sushi
use <net/tcp>

fn main() i32:
    match connect("localhost", 1):
        Result.Ok(_) -> println("connected")
        Result.Err(NetError.ConnectionRefused) -> println("nothing listens there")
        Result.Err(_) -> println("failed")
    return 0
```

## See also

- [Socket primitives](socket.md) -- the `errno` mapping behind each variant
- [I/O errors](../io/error.md) -- `IoError`, the channel a contract method answers, and the conversion `NetError as IoError`
- [Unit namespaces](../../design/unit-namespaces.md) -- how an import and a re-export bring a name
