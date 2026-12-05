"""Case Conversion String Operations"""

from typing import Callable

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import ascii_of
from ..common import build_string_struct, declare_malloc, string_or_empty
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.ir_builders import IRLoopBuilder, IRStructBuilder
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc

ByteMap = Callable[[ir.IRBuilder, ir.Value, ir.Value], ir.Value]


def _shift_letter(builder: ir.IRBuilder, byte: ir.Value, first: str, delta: int) -> ir.Value:
    """`byte + delta` when `byte` is one of the 26 ASCII letters from `first`, else `byte`."""
    i8 = byte.type
    offset = builder.sub(byte, ir.Constant(i8, ord(first)), name="letter_offset")
    is_letter = builder.icmp_unsigned("<=", offset, ir.Constant(i8, 25), name="is_letter")
    return builder.select(is_letter, builder.add(byte, ir.Constant(i8, delta)), byte)


def _upper(builder: ir.IRBuilder, byte: ir.Value, _index: ir.Value) -> ir.Value:
    return _shift_letter(builder, byte, "a", -32)


def _lower(builder: ir.IRBuilder, byte: ir.Value, _index: ir.Value) -> ir.Value:
    return _shift_letter(builder, byte, "A", 32)


def _cap(builder: ir.IRBuilder, byte: ir.Value, index: ir.Value) -> ir.Value:
    is_first = builder.icmp_unsigned("==", index, ir.Constant(index.type, 0), name="is_first")
    return builder.select(is_first, _upper(builder, byte, index), _lower(builder, byte, index))


def _emit_byte_map(module: ir.Module, func_name: str, byte_map: ByteMap) -> ir.Function:
    """Emit `{i8*, i64, i8} <func_name>({i8*, i64, i8} str)`: a new string whose byte `i` is
    `byte_map(byte, i)`, with the ASCII bit of `str`."""
    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    _, _, _, i64, string_type = get_string_types()
    malloc = declare_malloc(module)

    func = ir.Function(module, ir.FunctionType(string_type, [string_type]), name=func_name)
    func.args[0].name = "str"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    data, size = IRStructBuilder.extract_fat_pointer_fields(builder, func.args[0])
    ascii = ascii_of(builder, func.args[0])

    def build(b: ir.IRBuilder) -> ir.Value:
        new_data = emit_checked_malloc(b, malloc, size, name="new_data")

        def body(loop: ir.IRBuilder, i: ir.Value) -> None:
            byte = loop.load(loop.gep(data, [i], name="src_ptr"), name="byte")
            loop.store(byte_map(loop, byte, i), loop.gep(new_data, [i], name="dst_ptr"))

        b.position_at_end(IRLoopBuilder.build_counting_loop(
            func, b, ir.Constant(i64, 0), size, body, i64))
        return build_string_struct(b, new_data, size, owned=1, ascii=ascii, name="mapped")

    builder.ret(string_or_empty(builder, size, build))
    return func


def emit_string_upper(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_upper({i8*, i64, i8} str)`."""
    return _emit_byte_map(module, "string_upper", _upper)


def emit_string_lower(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_lower({i8*, i64, i8} str)`."""
    return _emit_byte_map(module, "string_lower", _lower)


def emit_string_cap(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_cap({i8*, i64, i8} str)`."""
    return _emit_byte_map(module, "string_cap", _cap)
