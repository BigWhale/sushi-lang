# UDP

[← Back to Standard Library](../../standard-library.md)

`UdpSocket`: bind a datagram socket, send to a peer, and receive from one.

## Import

```sushi
use <net/udp>
```

The import brings `NetError`, the channel every method answers: the module re-exports [`<net/error>`](error.md), so a unit that matches on an error writes no second line. It also re-exports [`<net/ip>`](ip.md), so `IpAddr` and its methods come with it: `dg.peer()` answers the sender as an `IpAddr`.

## Overview

`net/udp` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it.

A datagram socket has no peer of its own, so every send names its destination and every receive answers with a `Datagram`: the bytes, and who sent them. That is not a convenience — an unconnected socket cannot be asked afterwards, because the sender exists only at the instant its datagram arrives.

**A socket owns its descriptor.** `UdpSocket` implements `Drop`, so it moves to one owner and closes itself when that owner leaves scope. Handing a socket to a `nom` parameter transfers it; a later use of the old name is [CE2405](../../error-catalog.md#ce2405). `s.close()` is for the caller who has to see a failed close. It declares `nom self` and CONSUMES the handle, as `<net/tcp>`'s handles do, so the descriptor is released exactly once and the scope exit that follows has nothing to close. A use after a close (a second `close()`, a `recv_from`, a `local_port()`) is **[CE2435](../../error-catalog.md#ce2435)** while compiling, rather than an `EBADF` at run time.

`bind` is the one free function; everything with a receiver is an extension method with the `| NetError` channel.

## Types

```sushi
public opaque struct UdpSocket:
    i32 fd
```

The struct is opaque: a program cannot construct one with its field or read the field ([`CE3025`](../../error-catalog.md#ce3025)). It implements the [`Socket`](handle.md#the-socket-perk) perk, which gives `descriptor()`, `adopt()`, `is_open()`, `local_port()`, `set_timeouts()` and `share()`.

`Datagram` is a predefined struct, so it needs no import:

```sushi
public struct Datagram:
    u8[] data
    string peer_ip
    i32 peer_port
```

The `peer_ip` field is the sender's numeric text, as the receive rendered it. Every address that leaves the net modules is an [`IpAddr`](ip.md), so read the sender through `dg.peer()` (below) and not through the field.

## Constructor

### `bind(string host, i32 port) UdpSocket | NetError`

Bind a datagram socket. Port 0 asks the kernel to choose; `s.local_port()` reads it back. An empty host gives `NetError.ResolveFailed`; to bind all addresses, give `"0.0.0.0"` or `"::"` (see [Socket primitives](socket.md#the-host-of-a-call)).

## Methods

### `s.send_to(u8[] data, string host, i32 port) i64 | NetError`

Send one datagram. The destination is resolved on every call, so a tight loop to one peer resolves that peer each time round. Each answer of the lookup is tried in turn until one send works, so a socket of one family can send to a name that also has addresses of the other family.

### `s.send_to_ip(u8[] data, IpAddr addr, i32 port) i64 | NetError`

Send one datagram to an [`IpAddr`](ip.md), with no name lookup. Use it in a loop to one peer, and to answer a datagram: give `dg.peer()` and `dg.peer_port`. An `IpAddr` has no zone, so a v6 address goes with no zone. An address of the other family than the socket (a v6 address on a socket bound to a v4 address, or the reverse) gives the `NetError` that the system gives; the program does not stop.

```sushi
use <net/udp>

fn echo_one(UdpSocket s) ~ | NetError:
    let Datagram dg = s.recv_from(64)??
    s.send_to_ip(dg.data, dg.peer()??, dg.peer_port)??
    return Result.Ok(~)

fn main() i32:
    let UdpSocket s = bind("127.0.0.1", 0).realise(UdpSocket.adopt(-1))
    let u8[] data = from([1, 2, 3])
    println(s.send_to_ip(data, V4_LOOPBACK, s.local_port().realise(0)).is_ok())
    if (echo_one(s).is_err()):
        return 1
    return 0
```

### `s.recv_from(i64 max) Datagram | NetError`

Wait for one datagram. A datagram longer than `max` is truncated and the rest is lost, which is how the protocol works. A negative `max` stops the program with [`RE2026`](../../error-catalog.md#re2026), and a `max` above the largest length of an array is capped to that length. A sender whose address cannot be rendered leaves `peer_ip` empty rather than failing the receive: the bytes did arrive.

```sushi
use <net/udp>

fn exchange() ~ | NetError:
    let UdpSocket a = bind("127.0.0.1", 0)??
    let UdpSocket b = bind("127.0.0.1", 0)??
    b.set_timeouts(5000, 5000)??

    let i32 port_b = b.local_port()??
    let u8[] greeting = "Mostly Harmless".to_bytes()
    a.send_to(greeting, "127.0.0.1", port_b)??

    match b.recv_from(64):
        Result.Ok(dg) ->
            let IpAddr sender = dg.peer()??
            let string text = string.from_bytes(nom dg.data.clone()).realise("")
            println("{sender.text()} said {text}")
        Result.Err(_) -> println("nothing arrived")

    a.close()??
    b.close()??
    return Result.Ok(~)

fn main() i32:
    match exchange():
        Result.Ok(_) -> return 0
        Result.Err(_) -> return 1
```

### `dg.peer() IpAddr | NetError`

The sender of a datagram, as an `IpAddr`. It parses the `peer_ip` field. A sender that `recv_from` could not render left the field empty, and `peer()` answers `NetError.InvalidAddress` for it.

### `s.local_port() i32 | NetError`, `s.set_timeouts(i32 recv_ms, i32 send_ms) ~ | NetError`, `s.close(nom self) ~ | NetError`

The port that was bound, the bounds on a wait, and the close. The first two, and `s.share()`, are methods of the [`Socket`](handle.md#the-socket-perk) perk. The close consumes the handle, and a use after it is **[CE2435](../../error-catalog.md#ce2435)**. Without a call to `close()`, the socket closes at scope exit and a failure there is lost.

## Limitations

Blocking sockets only. A datagram longer than the maximum asked for is truncated.

## See also

- [Socket handles](handle.md) — the `Socket` perk
- [Socket primitives](socket.md) — the layer underneath
- [TCP](tcp.md) — the stream half
