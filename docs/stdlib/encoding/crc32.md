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

Both functions are bare: they cannot fail.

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
