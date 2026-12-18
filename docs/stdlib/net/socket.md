# Socket Primitives

[← Back to Standard Library](../../standard-library.md)

The raw BSD socket calls, as `Result`-returning primitives: `sock_tcp_connect`, `sock_tcp_listen`, `sock_tcp_accept`, `sock_send`, `sock_send_part`, `sock_recv`, `sock_close`, `sock_dup`, the timeouts, the UDP trio, and `sock_dns_resolve`.

## Import

```sushi
use <net/socket>
```

## Overview

`net/socket` is the low-level half of the network stack. It is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source, and each function is a wrapper over the C library in an `unsafe external` block (see [FFI](../../ffi.md)). The layout of a `sockaddr`, an `addrinfo` and a `struct timeval` comes from [`<sys/platform>`](../system/platform.md), so the module reads and writes them through `ptr` at the offsets of the host. No `ptr` is in a public signature: a descriptor is an `i32`, and an address leaves the module as numbers or as text.

**Most programs want `<net/tcp>`, `<net/udp>`, `<net/dns>` or `<net/url>` instead.** Those wrap these primitives in types and are what the examples below build on. Reach for `<net/socket>` when you want a descriptor without a wrapper.

**Hosts.** The module compiles only on macOS arm64 and Linux x86_64, the hosts of [`<sys/platform>`](../system/platform.md). On another host, a program that uses `<net/socket>` or a module that uses it gets CE3021.

Every function answers `Result@(T, NetError)`. A descriptor here is a bare `i32`, and closing it is the caller's business: a bare `i32` has no destructor. The handle types `TcpStream`, `TcpListener` and `UdpSocket` implement `Drop` and close their descriptor on scope exit, as a `File` does.

## Types

`NetError` is an `error` declaration of [`<net/error>`](error.md): that import
brings the bare name, and so do `<net/tcp>`, `<net/udp>`, `<net/dns>` and `<net/ip>`,
which re-export it. `use <net/socket>` alone does not bring the name: a unit that names
`NetError` with only that import gets CE2001, so add `use <net/error>`.
Every function here answers it:

```sushi
public error NetError:
    ConnectionRefused    ConnectionReset      TimedOut
    Closed               AddressInUse         AddressNotAvailable
    NetworkUnreachable   HostUnreachable      ResolveFailed
    PermissionDenied     TooManyOpen          InvalidAddress
    Interrupted          MessageTooLarge      Other
```

Two of the mappings are worth knowing:

- **`TimedOut` covers `EAGAIN`.** Every socket this module creates is blocking, so `EAGAIN` from a read or a write can only mean the timeout you asked for expired — that is how POSIX reports a socket timeout, `connect` reporting `ETIMEDOUT` instead. `EINPROGRESS` also gives `TimedOut`: a blocking `connect` gives it when the send timeout (`SO_SNDTIMEO`) expires, for example on Linux.
- **`Closed` covers `EBADF`.** An operation on a descriptor that was already closed names the condition rather than falling through to `Other`.

`ResolveFailed` is the one variant no `errno` reaches: `getaddrinfo` answers with an `EAI_*` code, which is not `errno` and whose sign is not even the same on macOS and Linux. `EAI_SYSTEM` is the exception: it means that the failure is in `errno`, and the function gives the `NetError` of that `errno`. `NetError.from_errno` in `<net/error>` is the one map from an `errno` to a variant.

### The host of a call

A host is a name or a numeric address. Each function that takes a host calls `getaddrinfo` with no family hint, and tries each answer in the order of the list until one works. When each answer fails, the error of the last answer is the result.

**An empty host gives `NetError.ResolveFailed`.** It is not the wildcard address. To listen on all the addresses of the host, give `"0.0.0.0"` (each IPv4 address) or `"::"` (each IPv6 address; IPv4 too, as V4-mapped addresses, when the system lets an IPv6 socket accept IPv4, which is the default on macOS and Linux).

## Functions

### `sock_tcp_listen(string host, i32 port, i32 backlog) i32 | NetError`

Bind a listening socket. An empty host gives `NetError.ResolveFailed`; give `"0.0.0.0"` or `"::"` for all addresses. Port 0 asks the kernel to choose one, and `sock_local_port` reads back what it chose — which is what lets a test bind without naming a port. `SO_REUSEADDR` is always set, so a port whose last connection is still in `TIME_WAIT` binds again at once.

### `sock_local_port(i32 fd) i32 | NetError`

The port a descriptor actually bound, through `getsockname`.

```sushi
use <net/socket>

fn main() i32:
    match sock_tcp_listen("127.0.0.1", 0, 8):
        Result.Ok(fd) ->
            let i32 port = sock_local_port(fd).realise(-1)
            println("listening on {port}")
            sock_close(fd).realise(-1)
        Result.Err(_) -> println("could not listen")

    return 0
```

### `sock_tcp_connect(string host, i32 port) i32 | NetError`

Connect to a host and port. The host may be a name or a numeric address; a name is resolved and every answer is tried in turn. There is **no connect timeout** — that needs a non-blocking socket and `select` — so an address that answers nothing waits for the kernel to give up.

### `sock_tcp_accept(i32 fd) (i32, i32, u64, u64) | NetError`

Take the next connection waiting on a listener, and the peer address that `accept(2)` wrote. The tuple is `(fd, version, high, low)`: the new descriptor, the IP version (`4`, `6`, or `0` for another address family), and the address bits. An IPv4 address is the low 32 bits of `low`; an IPv6 address is `high` then `low`, as `IpAddr.V6` holds it. `TcpListener.accept()` builds the `IpAddr` from these. A listener with a receive timeout makes this answer `TimedOut` when no connection arrives before the timeout expires. The function reads the timeout with `getsockopt` and waits with `poll` before it calls `accept`, on each platform, because macOS does not apply `SO_RCVTIMEO` to `accept`. A known limit: on macOS, when `poll` reports a connection and the connection is reset (or another holder of the descriptor accepts it) before `accept` runs, `accept` can wait with no limit. On Linux, `SO_RCVTIMEO` still bounds that `accept`.

### `sock_send(i32 fd, u8[] data) i64 | NetError`

Write bytes, and answer how many went. **One write may take fewer bytes than it was offered**; `send_all()` in `<net/tcp>` is the loop. One call gets at most 1 GiB, so a larger buffer gives a short count. The buffer stays the caller's: this borrows it and never frees it.

### `sock_send_part(i32 fd, u8[] data, i64 part) i64 | NetError`

`sock_send` with the part size as an argument: the one `send(2)` call gets at most `part` bytes of `data`. `sock_send` calls it with a part of 1 GiB. A test calls it with a part of a few bytes, so that a short buffer gives a short count: a test of the 1 GiB part needs a buffer of more than 1 GiB. **A part less than 1 stops the program** with [`RE2026`](../../error-catalog.md#re2026). All else is the same as `sock_send`.

### `sock_recv(i32 fd, i64 max) u8[] | NetError`

Read what one read gives, up to `max` bytes. **A negative `max` stops the program** with [`RE2026`](../../error-catalog.md#re2026), as a negative count of `fd_read` in `<io/files>` does. A `max` above the largest length of an array (2147483647) is capped to that length.

**An empty answer means the peer closed cleanly.** `recv` sets no `errno` at the end of a stream, so reporting an error there would report a stale one. A timeout is the other case and answers `Err(TimedOut)`, which leaves the two unambiguous — so `while data.len() > 0` is a correct read loop.

### `sock_close(i32 fd) i32 | NetError`

Close a descriptor. For a descriptor that no handle owns, `close_socket(poke i32 fd)` in
[`<net/handle>`](handle.md#close_socketpoke-i32-fd-neterror) is the guarded form: it closes
the descriptor once and writes `-1` over the slot, so a second call closes nothing.

### `sock_dup(i32 fd) i32 | NetError`

A **second descriptor over the same open socket**: `dup(2)`. It is the socket twin of `<io/files>`'s `fd_dup`, and `share()` of the [`Socket`](handle.md#the-socket-perk) perk is written on it. Closing one descriptor leaves the other open, and a connection waiting on the port goes to whichever one accepts first.

### `sock_peer_ip(i32 fd) string | NetError` and `sock_peer_port(i32 fd) i32 | NetError`

Who is at the other end. The address is rendered numerically and asks no resolver, so neither call makes a network request. They are separate so that a test can assert the address — which is fixed — without asserting an ephemeral port. This layer answers the address as text; `TcpStream.peer_ip()` in `<net/tcp>` reads it into an `IpAddr`, because every address that leaves the net modules is one.

### `sock_peer(i32 fd) (i32, u64, u64, i32) | NetError`

The other end, from one `getpeername(2)` call, as `(version, high, low, port)`. The address is in the shape that `sock_tcp_accept` gives: the IP version (`4`, `6`, or `0` for another address family) and the address bits. `TcpStream.peer()` and `TcpStream.peer_ip()` in `<net/tcp>` build the `IpAddr` from these bits in the same way that `TcpListener.accept()` does.

### `sock_set_recv_timeout(i32 fd, i32 ms)` and `sock_set_send_timeout(i32 fd, i32 ms)`

Bound how long a read or a write may wait; both answer `Result@(i32, NetError)`. A bound that expires answers `NetError.TimedOut`. A bound of 0 removes the bound. A negative bound that is not a multiple of 1000 (for example -1 or -1500) gives an error on each platform; a negative multiple of 1000 gives an error on macOS, and on Linux it gives `Ok(0)` and removes the bound.

The receive bound of a listening socket is also the bound of `sock_tcp_accept`, on each platform.

### `sock_udp_bind(string host, i32 port) i32 | NetError`

Bind a datagram socket. `SO_REUSEADDR` is deliberately **not** set here: on a datagram socket it means several sockets sharing a port, which is a different thing to ask for.

### `sock_udp_send_to(i32 fd, u8[] data, string host, i32 port) i64 | NetError`

Send one datagram. The destination is resolved on every call, and each answer of the lookup is tried in turn until one `sendto` works; the error of the last answer wins. So a socket of one family can send to a name that also has addresses of the other family (for example a v4 socket to `localhost` when `::1` is the first answer).

### `sock_udp_send_to_ip(i32 fd, u8[] data, i32 version, u64 high, u64 low, i32 port) i64 | NetError`

Send one datagram to an IP address, with no name lookup. The address is in the shape of `sock_tcp_accept`: the version (4 or 6), then the high and the low 64 bits in host byte order; a v4 address is the low 32 bits of `low`. A v6 address has no zone. Another version gives `NetError.InvalidAddress`, and an address of a family that the socket does not take gives the `NetError` of the system. `UdpSocket.send_to_ip` of [`<net/udp>`](udp.md) calls it.

### `sock_udp_recv_from(i32 fd, i64 max) (u8[], i32, u64, u64, i32) | NetError`

Wait for one datagram and answer it with its sender. A datagram longer than `max` is cut to `max` bytes. `max` follows the rule of `sock_recv`: a negative `max` stops the program with `RE2026`, and a `max` above the largest length of an array is capped. The answer is the bytes, then the sender in the shape of `sock_peer`: the version (`4`, `6`, or `0` for another address family), the high and the low 64 bits, and the port. A sender of version `0` does not fail the receive. `UdpSocket.recv_from` of [`<net/udp>`](udp.md) makes a `Datagram` from it.

The sender rides along with the bytes because an unconnected datagram socket has no `getpeername`: the sender exists only at the instant its datagram arrives.

### `sock_dns_resolve(string host) string[] | NetError`

Resolve a name to numeric address texts. An IPv6 text can have a zone (`fe80::1%en0`).

### `sock_dns_addresses(string host) (i32, u64, u64)[] | NetError`

Resolve a name to addresses as numbers: the version (`4` or `6`), then the high and the low 64 bits, in the order of the resolver. An answer of another family is skipped, and the zone of an IPv6 answer is not in the numbers. [`<net/dns>`](dns.md) makes `IpAddr` values from these, which is what most callers want.

## See also

- [TCP](tcp.md) — `TcpStream` and `TcpListener` over these primitives
- [UDP](udp.md) — `UdpSocket`
- [DNS](dns.md) — a name resolved into typed addresses
- [IP addresses](ip.md) — `IpAddr`, parse and format
- [URLs](url.md) — lexical URL splitting
