# URLs

[← Back to Standard Library](../../standard-library.md)

`Url`: an absolute URL split into its RFC 3986 parts. Pure Sushi, no system call.

## Import

```sushi
use <net/url>
```

## Overview

`net/url` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it.

The split is **lexical** and stops there: no name lookup, no percent decoding, and no address validation. A host is kept as written, and it can be a name as well as an address, so it is text and not an `IpAddr`. A caller that wants an `IpAddr` hands `u.host` to `<net/ip>` itself. This module does not import that one, so a program that only parses URLs does not compile the IPv6 parser.

The generic split follows **RFC 3986**. A scheme rule applies on top of it only where an RFC states one: **RFC 9110** for `http` and `https`, and **RFC 6455** for `ws` and `wss`. **RFC 8089** gives no extra rule for `file`: `file:///x`, `file://host/x` and `file:/x` all follow the generic syntax.

## Types

```sushi
public struct Url:
    string scheme
    bool authority
    string userinfo
    string host
    i32 port
    string path
    string query
    string fragment

public error UrlError:
    Empty    NoScheme    BadScheme
    NoHost   BadPort     UnclosedHost
```

## Functions

### `parse_url(string text) Url | UrlError`

Split an absolute URL. The scheme and the host are lowercased; every other part is kept as written. A part the text did not carry is empty, and a port it did not carry is **0**. `authority` is true when the text has `//` after the scheme, also when the authority is empty.

```sushi
use <net/url>

fn main() i32:
    match parse_url("https://omakase.lubica.net/api/v1/packages?q=json"):
        Result.Ok(u) ->
            println("{u.scheme} {u.host} {u.port_or_default().realise(0)} {u.path}")
        Result.Err(e) -> println("{e.text()}")

    return 0
```

The rules, and the RFC for each:

- **The host can be empty** (RFC 3986 §3.2.2). `file:///etc/hosts` has an empty authority, and RFC 8089 §2 reads it as the local machine. `authority` tells it from `file:/etc/hosts`, which has no authority; the host is empty in the two.
- **The port can be empty** (RFC 3986 §3.2.3, `port = *DIGIT`). `http://h:/a` parses with the port 0, and leading zeros are valid (`h:00080` is 80). The value must be 1 to 65535, else `UrlError.BadPort`.
- **A port of 0 means the text did not carry one**, or the port was empty. The scheme's default is a separate question, so the struct never claims a port that was not written.
- **`http`, `https`, `ws` and `wss` need a host** (RFC 9110 §4.2.1 and §4.2.2, RFC 6455 §3). `http:///a`, `http:/a` and `ws://:80/` give `UrlError.NoHost`. Every other scheme accepts an empty host and no authority.
- **`http`, `https`, `ws` and `wss` give `/` to an empty path** (RFC 3986 §6.2.3, RFC 9110 §4.2.3). That is what makes `http://host` and `http://host/` one address. Every other scheme keeps its path exactly: `foo://h` has an empty path.

The query is the **raw** text after `?`, not a list of pairs: whether `&` or `;` separates them and what a repeated key means is the caller's policy, not this module's.

`parse_url` is the one free function. The questions a parsed URL answers are **bare** extension methods — none of them can fail, so none carries a wrapper.

### `u.port_or_default() Maybe@(i32)`

The written port, or the scheme's default. The known schemes are `http` 80, `https` 443, `ws` 80, `wss` 443, `ftp` 21 and `ssh` 22; anything else with no port answers `Maybe.None()`.

### `u.host_is_ipv6_literal() bool`

Whether the host was written bracketed, as `http://[::1]:8080/`. The brackets are not kept in `host`, so this is the only way to tell a literal from a name after parsing.

### `u.text() string`

Rebuild the URL as canonical text. The `//` and the authority are written when `authority` is true, also for an empty host, so each form comes back as it was: `file:///x` as `file:///x`, `foo://` as `foo://`, and `mailto:a@b` as `mailto:a@b`. A port of 0 (none written, or empty) and a port equal to the scheme's default are dropped with their `:` (RFC 3986 §3.2.3 and §6.2.3), so `http://h:/a` comes back as `http://h/a`. An IPv6 host is bracketed again, and an empty userinfo, query or fragment writes no delimiter.

### `e.text() string`

One stable line per `UrlError` refusal.

`Url` and `UrlError` implement `Display`: `"{u}"` and `println(u)` give the same text as `u.text()`, and `"{e}"` the same text as `e.text()`.

## Limitations

An absolute URL only: a relative reference is refused, because there is no base to resolve it against. No percent decoding and no IDNA. A port is read as written and is not checked against the scheme. The characters of the userinfo, the host, the path, the query and the fragment are not checked against the RFC 3986 alphabet.

## See also

- [IP addresses](ip.md) — reading `u.host` when it is a literal
- [TCP](tcp.md) — connecting to `u.host` and `u.port_or_default()`
