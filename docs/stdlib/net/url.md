# URLs

[← Back to Standard Library](../../standard-library.md)

`Url`: an absolute URL split into its RFC 3986 parts. Pure Sushi, no system call.

## Import

```sushi
use <net/url>
```

## Overview

`net/url` is a **Sushi-source** standard-library module: it ships as bundled `.sushi` source and is merged as a compilation unit when you import it.

The split is **lexical**: no name lookup and no percent decoding. Each part is checked against its RFC 3986 alphabet, and a bracketed IP literal against the IPv6 and IPvFuture grammar. A host can be a name as well as an address, so it is text and not an `IpAddr`. A caller that wants an `IpAddr` hands `u.host` to `<net/ip>` itself. This module does not import that one, so a program that only parses URLs does not compile the IPv6 parser.

The generic split follows **RFC 3986**. A scheme rule applies on top of it only where an RFC states one: **RFC 9110** for `http` and `https`, **RFC 6455** for `ws` and `wss`, and **RFC 8089** for `file`.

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
    Empty          NoScheme       BadScheme
    NoHost         BadPort        UnclosedHost
    BadAuthority   BadCharacter   BadHost
    Fragment
```

## Functions

### `parse_url(string text) Url | UrlError`

Split an absolute URL. The scheme and the host are lowercased; every other part is kept as written. In the host, the hex digits of a `%XX` triplet are upper case (RFC 3986 §6.2.2.1), so `http://%7ex.COM/` has the host `%7Ex.com`. A part the text did not carry is empty, and a port it did not carry is **0**. `authority` is true when the text has `//` after the scheme, also when the authority is empty.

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
- **The port can be empty** (RFC 3986 §3.2.3, `port = *DIGIT`). `http://h:/a` parses with the port 0, and leading zeros are valid (`h:00080` is 80). The value must be 1 to 65535, else `UrlError.BadPort`. RFC 3986 allows any digits; this module refuses 0 and a value above 65535 on purpose, because the struct keeps 0 for "no port" and an `i32` port above 65535 cannot be connected to.
- **A port of 0 means the text did not carry one**, or the port was empty. The scheme's default is a separate question, so the struct never claims a port that was not written.
- **`http`, `https`, `ws` and `wss` need a host** (RFC 9110 §4.2.1 and §4.2.2, RFC 6455 §3). `http:///a`, `http:/a` and `ws://:80/` give `UrlError.NoHost`. Every other scheme accepts an empty host and no authority.
- **`http`, `https`, `ws` and `wss` give `/` to an empty path** (RFC 3986 §6.2.3, RFC 9110 §4.2.3). That is what makes `http://host` and `http://host/` one address. A `file` URL with an authority does the same, because its path is absolute (RFC 8089 §2): `file://h` is `file://h/`. Every other scheme keeps its path exactly: `foo://h` has an empty path.
- **Each part has its alphabet** (RFC 3986 §3.2.1, §3.2.2, §3.3, §3.4, §3.5): the unreserved characters, the sub-delims and `%` with two hex digits, then `:` in the userinfo; `:`, `@` and `/` in the path; and also `?` in the query and the fragment. Another character, or a `%` with no two hex digits after it, gives `UrlError.BadCharacter`: `http://h/a b` is refused. The percent-encoding is checked, not decoded.
- **A byte of 0x80 or more is accepted** in each part but the scheme, as a UTF-8 character of an IRI (RFC 3987 §2.2). So `http://h/café` parses, and its path keeps its bytes.
- **An authority has at most one `@`** (RFC 3986 §3.2.1), else `UrlError.BadAuthority`.
- **The text in brackets is an IPv6 address or an IPvFuture literal** (RFC 3986 §3.2.2), else `UrlError.BadHost`: `http://[zz]/` is refused. An IPv6 host loses its brackets; an IPvFuture host such as `[v1.x]` keeps them, because a name can have the same text. A zone (`%25eth0`, RFC 6874) is not part of RFC 3986 and is refused.
- **`ws` and `wss` refuse a fragment and a userinfo** (RFC 6455 §3). `ws://h/#f` gives `UrlError.Fragment`, also with an empty fragment, and `ws://u@h/` gives `UrlError.BadAuthority`.
- **`http` and `https` keep a userinfo.** RFC 9110 §4.2.4 says that a recipient SHOULD treat `http://u:p@h/` as an error. It is a SHOULD and not a MUST, so `parse_url` accepts it and the caller decides.

The query is the **raw** text after `?`, not a list of pairs: whether `&` or `;` separates them and what a repeated key means is the caller's policy, not this module's.

`parse_url` is the one free function. The questions a parsed URL answers are **bare** extension methods — none of them can fail, so none carries a wrapper.

### `u.port_or_default() Maybe@(i32)`

The written port, or the scheme's default. The known schemes are `http` 80, `https` 443, `ws` 80, `wss` 443, `ftp` 21 and `ssh` 22; anything else with no port answers `Maybe.None()`.

### `u.host_is_ipv6_literal() bool`

Whether the host was written as a bracketed IPv6 address, as `http://[::1]:8080/`. The brackets are not kept in `host`, so this is the only way to tell a literal from a name after parsing. An IPvFuture host keeps its brackets and gives `false`.

### `u.text() string`

Rebuild the URL as canonical text. The `//` and the authority are written when `authority` is true, also for an empty host, so each form comes back as it was: `file:///x` as `file:///x`, `foo://` as `foo://`, and `mailto:a@b` as `mailto:a@b`. A port of 0 (none written, or empty) and a port equal to the scheme's default are dropped with their `:` (RFC 3986 §3.2.3 and §6.2.3), so `http://h:/a` comes back as `http://h/a`. An IPv6 host is bracketed again (an IPvFuture host holds its brackets already), and an empty userinfo, query or fragment writes no delimiter.

### `e.text() string`

One stable line per `UrlError` refusal.

`Url` and `UrlError` implement `Display`: `"{u}"` and `println(u)` give the same text as `u.text()`, and `"{e}"` the same text as `e.text()`.

## Limitations

An absolute URL only: a relative reference is refused, because there is no base to resolve it against. No percent decoding and no IDNA. A port is read as written and is not checked against the scheme. A port of 0 is refused (see above). No zone in an IPv6 literal.

## See also

- [IP addresses](ip.md) — reading `u.host` when it is a literal
- [TCP](tcp.md) — connecting to `u.host` and `u.port_or_default()`
