# CRC-32

[← Back to Standard Library](../../standard-library.md)

The CRC-32 check value of bytes.

## Import

```sushi
use <encoding/crc32>
```

## Overview

`encoding/crc32` is a **Sushi-source** standard-library module: it ships as bundled
`.sushi` source, and the compiler merges it as a compilation unit when you import it.

The CRC is the CRC-32 of gzip, zip and PNG: reflected, polynomial `0xEDB88320`, with the
start value and the end mask of all bits set. The values are the same as `crc32` of zlib.
The check value of the text `123456789` is `3421780262` (`0xCBF43926`).

A CRC finds accidental changes in data, for example a damaged file. It is **not** a
digest. An attacker can make data with a chosen CRC, so do not use it for security.

The functions and the methods of `Crc32` are bare: they cannot fail. The `Writer` methods
have the error arm of the contract, and they always give `Ok`.

## Functions

### `crc32(u8[] data) -> u32`

Gives the CRC-32 of the bytes. An empty array gives `0`.

```sushi
use <encoding/crc32>

fn main() i32:
    println(crc32("123456789".as_bytes()))   # 3421780262
    return 0
```

### `crc32_update(u32 crc, u8[] data) -> u32`

Continues a CRC over more bytes. Start with `0`. `crc32_update(crc32_update(0, a), b)` is
the CRC of `a` and then `b`, and `crc32(d)` is `crc32_update(0, d)`.

```sushi
use <encoding/crc32>

fn main() i32:
    let u32 crc = crc32_update(0, "1234".as_bytes())
    crc := crc32_update(crc, "56789".as_bytes())
    println(crc)   # 3421780262
    return 0
```

## Types

### `Crc32`

A CRC-32 computation in progress. The struct is opaque: use `new` and the methods. It is the
same computation as `crc32_update`, with the CRC kept in the value.

- `Crc32.new() -> Crc32` starts a computation. Its value is `0`. With `use <default>`,
  `Crc32.default()` gives the same new computation.
- `update(poke self, u8[] data)` takes more bytes. An empty array changes nothing.
- `finish() -> u32` gives the CRC-32 of the bytes so far. It does not end the computation:
  a later `update` continues the same CRC, and `finish` can be called again.

Pieces of any size give the same value as `crc32` of the whole.

```sushi
use <encoding/crc32>

fn main() i32:
    let Crc32 h = Crc32.new()
    h.update("1234".as_bytes())
    h.update("56789".as_bytes())
    println(h.finish())   # 3421780262
    return 0
```

### `Crc32` is a `Writer`

`Crc32` implements [`Writer`](../io/contracts.md). `write_bytes` gives the bytes to
`update`, and `write`, `writeln` and `flush` are the defaults of the contract. So a generic
over `Writer` can give the CRC of what it writes. The contract has the error arm
`| IoError`, but a write to a `Crc32` always gives `Ok`.

```sushi
use <encoding/crc32>

fn main() i32:
    let Crc32 h = Crc32.new()
    if (h.write("123456789").is_err()):
        return 1
    println(h.finish())   # 3421780262
    return 0
```

`<encoding/crc32>` imports `<io/contracts>` for this. That adds the units `<io/contracts>`,
`<io/error>`, `<net/error>`, `<sys/platform>` and `<collections/string_builder>` to a
program that uses the CRC.
