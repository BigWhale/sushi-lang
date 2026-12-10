# HMAC

The keyed digests HMAC-SHA-256 and HMAC-SHA-512 (RFC 2104).

## Import

```sushi
use <crypto/hmac>
```

## Overview

`crypto/hmac` is a **Sushi-source** standard-library module: it ships as bundled
`.sushi` source, and the compiler merges it as a compilation unit when you import it. It
uses [`<crypto/sha2>`](sha2.md).

A tag is a `u8[]` of bytes. To make text of it, use `encode` of
[`<encoding/hex>`](../encoding/hex.md). A key can have any length. A key that is longer than
the block of the digest (64 bytes for SHA-256, 128 bytes for SHA-512) is hashed first.

!!! warning
    Compare a tag with `tags_equal`, never with `==`. The `==` operator can stop at the
    first byte that differs, and the time it takes shows how many bytes were right.

## Functions

### `hmac_sha256(u8[] key, u8[] message) -> u8[]`

Gives the HMAC-SHA-256 tag of the message, 32 bytes long.

### `hmac_sha512(u8[] key, u8[] message) -> u8[]`

Gives the HMAC-SHA-512 tag of the message, 64 bytes long.

```sushi
use <crypto/hmac>
use <encoding/hex>

fn main() i32:
    let u8[] key = "Jefe".as_bytes()
    let u8[] message = "what do ya want for nothing?".as_bytes()
    println(encode(hmac_sha256(key, message)))
    println(encode(hmac_sha512(key, message)))
    return 0
```

This prints the tags of RFC 4231, test case 2:

```
5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843
164b7a7bfcf819e2e395fbe73b56e0a387bd64222e831fd610270cd7ea2505549758bf75c05a994a6d034f65f8f0e6fdcaeab1a34d4a6b4b636e070a38bce737
```

### `tags_equal(u8[] a, u8[] b) -> bool`

Checks if two tags are equal. It gives `false` if the lengths differ. When the lengths are
equal, the function reads every pair of bytes and has no early exit, so the time depends only
on the length.

The example signs a message and checks the tag.

```sushi
use <crypto/hmac>

fn main() i32:
    let u8[] key = "secret".as_bytes()
    let u8[] message = "pay 10 coins".as_bytes()
    let u8[] tag = hmac_sha256(key, message)
    let u8[] received = hmac_sha256(key, message)
    if (tags_equal(tag, received)):
        println("valid")
    else:
        println("not valid")
    return 0
```

This prints `valid`.
