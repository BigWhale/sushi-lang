# Networking

Sockets, TCP and UDP, name resolution, addresses and URLs.

## Chapters

- [Network errors](error.md) - `NetError`, the error vocabulary of the net modules
- [Socket primitives](socket.md) - The raw BSD calls
- [Socket handles](handle.md) - `Socket`, the perk of every socket handle, and `close_socket`, the one release of a socket descriptor
- [IP addresses](ip.md) - `IpAddr`, parse and format, both families
- [DNS](dns.md) - A host name resolved into typed addresses
- [URLs](url.md) - Lexical URL splitting
- [TCP](tcp.md) - `TcpStream` and `TcpListener`
- [UDP](udp.md) - `UdpSocket`, `send_to`, `send_to_ip` and `recv_from`

Back to the [Standard library](../../standard-library.md).
