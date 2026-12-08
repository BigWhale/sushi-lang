"""String Slice Operations"""

from typing import Callable

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64, string_view
from sushi_lang.backend.string_chars import emit_byte_offset, emit_char_count, emit_char_range
from sushi_lang.sushi_stdlib.src.results import emit_none, emit_some
from sushi_lang.sushi_stdlib.src.type_definitions import get_maybe_type, get_string_types


def emit_string_get(module: ir.Module) -> ir.Function:
    """Emit `Maybe<string> string_get(string str, i64 start, i64 end)`: a view of the
    characters `start..end`, or None when `0 <= start <= end <= count` is false. One
    character-range scan (`emit_char_range`) finds both byte offsets."""
    func_name = "string_get"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    _i8, _i8_ptr, _i32, i64, string_type = get_string_types()
    maybe_type = get_maybe_type(string_type)

    func = ir.Function(module, ir.FunctionType(maybe_type, [string_type, i64, i64]),
                       name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "start"
    func.args[2].name = "end"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    first, last, ok = emit_char_range(builder, func.args[0], func.args[1], func.args[2])
    in_range = func.append_basic_block("in_range")
    out_of_range = func.append_basic_block("out_of_range")
    builder.cbranch(ok, in_range, out_of_range)

    builder.position_at_end(in_range)
    view = string_view(builder, func.args[0], first, builder.sub(last, first, name="size"))
    builder.ret(emit_some(builder, maybe_type, view))

    builder.position_at_end(out_of_range)
    builder.ret(emit_none(builder, maybe_type))
    return func


_View = Callable[[ir.IRBuilder, ir.Value, ir.Value, ir.Value], ir.Value]


def _emit_take(module: ir.Module, func_name: str, view: _View) -> ir.Function:
    """Emit `{i8*, i64, i8} func_name({i8*, i64, i8} str, i64 n)`: the view that `view`
    makes of `str` from its size and `n`, with a negative `n` as 0."""
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func
    _i8, _i8_ptr, _i32, i64, string_type = get_string_types()
    func = ir.Function(module, ir.FunctionType(string_type, [string_type, i64]), name=func_name)
    func.args[0].name, func.args[1].name = "str", "n"
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    zero = ir.Constant(i64, 0)
    n = builder.select(builder.icmp_signed("<", func.args[1], zero), zero, func.args[1],
                       name="n_clamped")
    size = string_size_i64(builder, func.args[0], name="size")
    builder.ret(view(builder, func.args[0], size, n))
    return func


def emit_string_sleft(module: ir.Module) -> ir.Function:
    """Emit `string_sleft`: the first `n` characters. One scan: an `n` past the count gives
    -1 from `emit_byte_offset`, and so the whole string."""
    def left(builder: ir.IRBuilder, string: ir.Value, size: ir.Value, n: ir.Value) -> ir.Value:
        end = emit_byte_offset(builder, string, n)
        zero = ir.Constant(end.type, 0)
        end = builder.select(builder.icmp_signed("<", end, zero), size, end, name="byte_length")
        return string_view(builder, string, zero, end)

    return _emit_take(module, "string_sleft", left)


def emit_string_sright(module: ir.Module) -> ir.Function:
    """Emit `string_sright`: the last `n` characters, at most the count."""
    def right(builder: ir.IRBuilder, string: ir.Value, size: ir.Value, n: ir.Value) -> ir.Value:
        count = emit_char_count(builder, string)
        n = builder.select(builder.icmp_signed(">", n, count), count, n, name="n_final")
        start = emit_byte_offset(builder, string, builder.sub(count, n, name="start_char"))
        return string_view(builder, string, start, builder.sub(size, start, name="byte_length"))

    return _emit_take(module, "string_sright", right)
