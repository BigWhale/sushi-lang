# SHA-2

The SHA-2 digests of bytes (FIPS 180-4).

## Import

```sushi
use <crypto/sha2>
```

## Overview

`crypto/sha2` is a **Sushi-source** standard-library module: it ships as bundled
`.sushi` source, and the compiler merges it as a compilation unit when you import it.

It has SHA-256 and SHA-512. A digest is a `u8[]` of bytes. To make text of it, use `encode` of
[`<encoding/hex>`](../encoding/hex.md).

!!! warning
    A digest is **not** a password hash: it is fast and it has no salt. To compare a digest
    or a tag with a secret value, use `tags_equal` of
    [`<crypto/hmac>`](hmac.md), never `==`.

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

### `sha512(u8[] data) -> u8[]`

Gives the SHA-512 digest of the bytes, 64 bytes long.

```sushi
use <crypto/sha2>
use <encoding/hex>

fn main() i32:
    println(encode(sha512("abc".as_bytes())))
    return 0
```

This prints `ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f`.

## Types

### `Sha256`

A SHA-256 computation in progress. The struct is opaque: use `new` and the methods.

- `Sha256.new() -> Sha256` starts a computation. With `use <default>`, `Sha256.default()`
  gives the same new computation.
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

### `Sha512`

A SHA-512 computation in progress. It has the same shape as `Sha256`.

- `Sha512.new() -> Sha512` starts a computation. With `use <default>`, `Sha512.default()`
  gives the same new computation.
- `update(poke self, u8[] data)` takes more bytes. An empty array changes nothing.
- `finish(nom self) -> u8[]` ends the computation and gives the 64-byte digest. The value is
  consumed, so it cannot take more bytes.

```sushi
use <crypto/sha2>
use <encoding/hex>

fn main() i32:
    let Sha512 h = Sha512.new()
    h.update("ab".as_bytes())
    h.update("c".as_bytes())
    println(encode(h.finish()))
    return 0
```

This prints `ddaf35a193617abacc417349ae20413112e6fa4e89a97ea20a9eeee64b55d39a2192992a274fc1a836ba3c23a3feebbd454d4423643ce80e2a9ac94fa54ca49f`.

### `Sha256` and `Sha512` are a `Writer`

Both types implement [`Writer`](../io/contracts.md). `write_bytes` gives the bytes to
`update`, and `write`, `writeln` and `flush` are the defaults of the contract. So a generic
over `Writer` can hash what it writes. The contract has the error arm `| IoError`, but a
write to a hasher always gives `Ok`. `use <crypto/sha2>` is enough to call the methods;
a generic that names `Writer` also needs `use <io/contracts>`.

```sushi
use <crypto/sha2>
use <encoding/hex>
use <io/contracts>

fn emit@(W: Writer)(poke W dst) ~ | IoError:
    dst.write("ab")??
    dst.write("c")??
    return Result.Ok(~)

fn main() i32:
    let Sha256 h = Sha256.new()
    if (emit(poke h).is_err()):
        return 1
    println(encode(h.finish()))
    return 0
```

This prints `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`, the digest
of `abc`.

`<crypto/sha2>` imports `<io/contracts>` for this. That adds the units `<io/contracts>`,
`<io/error>`, `<net/error>`, `<sys/platform>` and `<collections/string_builder>` to a
program that hashes.
