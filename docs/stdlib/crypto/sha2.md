# SHA-2

The SHA-2 digests of bytes (FIPS 180-4).

## Import

```sushi
use <crypto/sha2>
```

## Overview

`crypto/sha2` is a **Sushi-source** standard-library module: it ships as bundled
`.sushi` source, and the compiler merges it as a compilation unit when you import it.

It has SHA-256 now. A digest is a `u8[]` of bytes. To make text of it, use `encode` of
[`<encoding/hex>`](../encoding/hex.md).

!!! warning
    A digest is **not** a password hash: it is fast and it has no salt. This code does not
    run in constant time, so do not use it to compare secrets.

## Functions

### `sha256(u8[] data) -> u8[]`

Gives the SHA-256 digest of the bytes, 32 bytes long.

```sushi
use <crypto/sha2>
use <encoding/hex>

fn main() i32:
    println(encode(sha256("abc".as_bytes())))
    return 0
```

This prints `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`.

## Types

### `Sha256`

A SHA-256 computation in progress. The struct is opaque: use the static and the methods.

- `Sha256.new() -> Sha256` starts a computation.
- `update(poke self, u8[] data)` takes more bytes. An empty array changes nothing.
- `finish(nom self) -> u8[]` ends the computation and gives the 32-byte digest. The value is
  consumed, so it cannot take more bytes.

Pieces of any size give the same digest as `sha256` of the whole.

```sushi
use <crypto/sha2>
use <encoding/hex>

fn main() i32:
    let Sha256 h = Sha256.new()
    h.update("ab".as_bytes())
    h.update("c".as_bytes())
    println(encode(h.finish()))
    return 0
```

This prints `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`.
