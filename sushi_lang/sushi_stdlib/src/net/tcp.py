"""TCP: accept. Connect and listen are Sushi source (`src_sushi/net/socket.sushi`)."""
from llvmlite import ir

from sushi_lang.sushi_stdlib.src._platform import get_platform_module
from sushi_lang.sushi_stdlib.src.net import addr
from sushi_lang.sushi_stdlib.src.net.errno import emit_errno_err_result
from sushi_lang.sushi_stdlib.src.results import emit_ok_result
from sushi_lang.sushi_stdlib.src.type_definitions import (
    get_basic_types,
    get_result_type,
    get_tuple_type,
    get_unit_enum_type,
)
from sushi_lang.backend.memory.allocas import entry_alloca


def generate_ir(module: ir.Module) -> None:
    """Emit every TCP symbol into the module."""
    generate_accept(module)


def generate_accept(module: ir.Module) -> None:
    """Emit `Result<{i32, i32, i64, i64}, NetError> sushi_net_sock_tcp_accept(i32 fd)`.

    The Ok payload is the tuple (descriptor, version, high, low). accept(2) already
    wrote the peer's address into the storage, so the peer costs no second system
    call; emit_read_address reads it, and <net/tcp> builds the IpAddr. The accepted
    descriptor does NOT inherit SO_NOSIGPIPE, so it is set here too.

    A listening socket carrying SO_RCVTIMEO makes accept() answer EAGAIN when
    it expires, which the table maps to TimedOut. That is what gives a test a
    bound rather than a hang.
    """
    from sushi_lang.backend.expressions.memory import calculate_llvm_type_size

    _i8, _i8_ptr, i32, i64 = get_basic_types()
    platform_net = get_platform_module('net')
    accept_fn = platform_net.declare_accept(module)

    accepted = get_tuple_type([i32, i32, i64, i64])
    result_type = get_result_type(accepted, get_unit_enum_type())
    func = ir.Function(module, ir.FunctionType(result_type, [i32]),
                       name="sushi_net_sock_tcp_accept")
    func.args[0].name = "fd"
    builder = ir.IRBuilder(func.append_basic_block(name="entry"))

    one_slot = addr.alloca_one_i32(builder, "opt_on")
    storage = addr.alloca_zeroed(builder, platform_net.SOCKADDR_STORAGE_SIZE, "ss")
    len_slot = entry_alloca(builder, i32, name="ss_len")
    builder.store(ir.Constant(i32, platform_net.SOCKADDR_STORAGE_SIZE), len_slot)

    fd = builder.call(accept_fn, [func.args[0], storage, len_slot], name="accepted_fd")
    ok = builder.icmp_signed(">=", fd, ir.Constant(i32, 0), name="accept_ok")

    success_bb = func.append_basic_block(name="success")
    failure_bb = func.append_basic_block(name="failure")
    builder.cbranch(ok, success_bb, failure_bb)

    builder.position_at_end(failure_bb)
    builder.ret(emit_errno_err_result(builder, module, result_type))

    builder.position_at_end(success_bb)
    addr.emit_nosigpipe(builder, module, fd, one_slot)
    version, high, low = addr.emit_read_address(builder, storage)
    value = ir.Constant(accepted, ir.Undefined)
    for index, part in enumerate((fd, version, high, low)):
        value = builder.insert_value(value, part, index, name=f"accepted_{index}")
    builder.ret(emit_ok_result(builder, result_type, value,
                               calculate_llvm_type_size(accepted)))
