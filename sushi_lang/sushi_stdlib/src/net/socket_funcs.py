"""The <net/socket> semantic interface: one table, now empty.

No IR lives here. The StdlibRegistry reads SOCKET_SIGNATURES through
signature_tables(). Each function of <net/socket> is Sushi source
(`src_sushi/net/socket.sushi`), so the table has no row. The registry path that
reads it is removed in a later change.
"""
from typing import Dict, List

from sushi_lang.semantics.typesys import Type
from sushi_lang.sushi_stdlib.src.signatures import Signature

SOCKET_SIGNATURES: Dict[str, Signature] = {}

SOCKET_FUNCTIONS: List[str] = list(SOCKET_SIGNATURES)


def get_builtin_socket_function_return_type(func_name: str) -> Type:
    """The declared return type: Result@(T, NetError) for every primitive."""
    sig = SOCKET_SIGNATURES.get(func_name)
    if sig is None:
        raise ValueError(f"Unknown socket function: {func_name}")
    return sig.return_type()
