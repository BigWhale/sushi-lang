"""The POSIX socket constants both platforms agree on.

sin_port and sin6_port are both at SOCKADDR_PORT_OFFSET, and
the address bytes are at SOCKADDR_IN_ADDR_OFFSET and SOCKADDR_IN6_ADDR_OFFSET on
both platforms; only the family field differs (see the platform files).

Every constant below was read from an offsetof probe on both platforms
(2026-08-30) and is asserted in tests/unit/test_net_platform_constants.py. The
ones that DISAGREE live in _platform/darwin/net.py and _platform/linux/net.py.
"""
AF_UNSPEC = 0
AF_INET = 2
SOCK_STREAM = 1
SOCK_DGRAM = 2
IPPROTO_TCP = 6
IPPROTO_UDP = 17
SHUT_RDWR = 2

AI_PASSIVE = 1
AI_NUMERICHOST = 4
NI_MAXHOST = 1025
INET6_ADDRSTRLEN = 46

# sockaddr_in is 16 bytes and sockaddr_in6 is 28 on both platforms, and the
# port sits at offset 2 in BOTH -- which is what lets connect-by-name patch the
# port into whatever getaddrinfo returned without ever branching on family.
SOCKADDR_IN_SIZE = 16
SOCKADDR_IN6_SIZE = 28
SOCKADDR_STORAGE_SIZE = 128
SOCKADDR_PORT_OFFSET = 2
# sin_addr (4 bytes) and sin6_addr (16 bytes), in network order. sin6_flowinfo
# is the 4 bytes between the port and sin6_addr.
SOCKADDR_IN_ADDR_OFFSET = 4
SOCKADDR_IN6_ADDR_OFFSET = 8

# struct addrinfo. ai_addr and ai_canonname are NOT here: they trade places
# between the platforms, so they live in the per-platform files.
ADDRINFO_SIZE = 48
AI_FLAGS_OFFSET = 0
AI_FAMILY_OFFSET = 4
AI_SOCKTYPE_OFFSET = 8
AI_PROTOCOL_OFFSET = 12
AI_ADDRLEN_OFFSET = 16
AI_NEXT_OFFSET = 40

# struct timeval. tv_usec is at offset 8 on both, but its WIDTH differs, so
# TIMEVAL_USEC_BITS is per-platform.
TIMEVAL_SIZE = 16
TIMEVAL_USEC_OFFSET = 8


__all__ = [
    "AF_UNSPEC", "AF_INET", "SOCK_STREAM", "SOCK_DGRAM", "IPPROTO_TCP",
    "IPPROTO_UDP", "SHUT_RDWR", "AI_PASSIVE", "AI_NUMERICHOST", "NI_MAXHOST",
    "INET6_ADDRSTRLEN", "SOCKADDR_IN_SIZE", "SOCKADDR_IN6_SIZE",
    "SOCKADDR_STORAGE_SIZE", "SOCKADDR_PORT_OFFSET", "SOCKADDR_IN_ADDR_OFFSET",
    "SOCKADDR_IN6_ADDR_OFFSET", "ADDRINFO_SIZE",
    "AI_FLAGS_OFFSET", "AI_FAMILY_OFFSET", "AI_SOCKTYPE_OFFSET",
    "AI_PROTOCOL_OFFSET", "AI_ADDRLEN_OFFSET", "AI_NEXT_OFFSET",
    "TIMEVAL_SIZE", "TIMEVAL_USEC_OFFSET",
]
