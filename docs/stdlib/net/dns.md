# DNS

[← Back to Standard Library](../../standard-library.md)

`resolve`: a host name turned into typed addresses.

## Import

```sushi
use <net/dns>
```

The import brings `NetError`, the channel `resolve` answers: the module re-exports [`<net/error>`](error.md), so a unit that matches on an error writes no second line.

## Overview

`net/dns` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it. It is `sock_dns_addresses` from `<net/socket>` with `IpAddr.from_words` from `<net/ip>` over each answer, so a caller is handed `IpAddr` and never a string it has to read for itself. This is the one rule of the net modules: every address that leaves them is an `IpAddr`, the peer of a `TcpStream` and the sender of a `Datagram` too.

An answer of a family that is not IP is **dropped** rather than failing the call. An IPv6 answer with a zone (`fe80::1%en0`) is kept **without the zone**, because an `IpAddr` has none.

## Functions

### `resolve(string host) IpAddr[] | NetError`

Resolve a name, or a numeric address, into addresses. **A text that is already an address answers with exactly that address and makes no network request.**

```sushi
use <net/dns>
use <net/ip>

fn main() i32:
    match resolve("localhost"):
        Result.Ok(addresses) ->
            foreach(a in addresses.iter()):
                println("{a.text()}")
        Result.Err(_) -> println("no answer")

    return 0
```

### `resolve_first(string host, bool want_v4) IpAddr | NetError`

The first answer of one family. The walk stops at that answer. `true` asks for IPv4, `false` for IPv6. When no answer is of that family the error is `NetError.InvalidAddress` rather than an empty list.

## Limitations

The order of the answers is the resolver's and is not stable between calls, so do not depend on it. There is no reverse lookup and no SRV.

## See also

- [IP addresses](ip.md) — what the answers are
- [TCP](tcp.md) — `connect` resolves a name for you
