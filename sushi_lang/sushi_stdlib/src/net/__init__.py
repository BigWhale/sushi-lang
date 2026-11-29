"""The <net/socket> bitcode unit: an empty module.

Each function of <net/socket> is Sushi source (`src_sushi/net/socket.sushi`). The
build still makes `net/socket.bc` until the registry path is removed, so this
makes a module with no function.
"""
from llvmlite import ir

from sushi_lang.sushi_stdlib.src.ir_common import create_stdlib_module
from sushi_lang.sushi_stdlib.src.net.socket_funcs import (  # noqa: F401
    SOCKET_FUNCTIONS,
    get_builtin_socket_function_return_type,
)


def generate_module_ir() -> ir.Module:
    """Generate the standalone LLVM IR module for <net/socket>."""
    return create_stdlib_module("net.socket")
