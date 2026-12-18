# Socket handles

[← Back to Standard Library](../../standard-library.md)

`Socket`: the perk that each socket handle of the net modules implements. `close_socket`:
the release of a socket descriptor.

## Import

```sushi
use <net/handle>

fn main() i32:
    return 0
```

[`<net/tcp>`](tcp.md) and [`<net/udp>`](udp.md) re-export this module (`public use`), so
a program that imports one of them has the perk and can call `close_socket` too. This
module re-exports [`<io/error>`](../io/error.md), because `share()` answers `IoError`.

## The `Socket` perk

`TcpStream`, `TcpListener` and `UdpSocket` implement `Socket`. An implementation writes
`descriptor` and `adopt`; the other four are default methods.

| Method | What it does |
|---|---|
| `descriptor() i32` | The descriptor, or `-1` when the handle holds none. The handle keeps the ownership, so do not close it. |
| `static adopt(i32 fd) Self` | Takes the ownership of a socket descriptor: `TcpStream.adopt(fd)`. The handle closes it at scope exit. The kind of the socket is not checked. `-1` gives a handle that is not open. |
| `is_open() bool` | Whether the handle holds a descriptor. |
| `local_port() i32 \| NetError` | The port at this end. After a bind to port 0, it reads the port that the kernel chose. |
| `set_timeouts(i32 recv_ms, i32 send_ms) ~ \| NetError` | Bounds a receive and a send. On a listener, the first value bounds `accept()`, and the second has no effect. |
| `share() Self \| IoError` | A second owning handle over the same socket (`dup(2)`). A timeout belongs to the socket, so it applies to the two handles. |

One generic function takes each kind of socket:

```sushi
use <net/tcp>
use <net/udp>

fn report@(S: Socket)(S socket, string label) ~ | NetError:
    socket.set_timeouts(5000, 5000)??
    println("{label} has a port: {socket.local_port()?? > 0}")
    return Result.Ok(~)

fn run() ~ | NetError:
    let TcpListener listener = listen("127.0.0.1", 0, 8)??
    let UdpSocket socket = bind("127.0.0.1", 0)??
    report(listener, "tcp")??      # tcp has a port: true
    report(socket, "udp")??        # udp has a port: true
    return Result.Ok(~)

fn main() i32:
    if (run().is_err()):
        return 1
    return 0
```

## Functions

### `close_socket(poke i32 fd) ~ | NetError`

```sushi
public fn close_socket(poke i32 fd) ~ | NetError
```

Releases a socket descriptor exactly once, and writes `-1` over the slot. A slot that
already reads `-1` is a success, and nothing is closed. This is the one place the guard
and the close are spelled: `close()` and the destructor of every handle in
[`<net/tcp>`](tcp.md) and [`<net/udp>`](udp.md) call it. A program that holds its sockets
as `TcpStream`, `TcpListener` or `UdpSocket` values never needs to call it; it is for a
descriptor that no handle owns.

```sushi
use <net/handle>

fn main() i32:
    let i32 slot = -1
    match close_socket(poke slot):
        Result.Ok(_) -> println("closed")
        Result.Err(_) -> println("close_socket failed")
    return 0
```

## See also

- [Net errors](error.md) — `NetError`, which `close_socket` answers
- [Socket primitives](socket.md) — `sock_close`, the call under it
