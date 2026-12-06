"""String Strip Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from ...common import string_view
from ..search import emit_string_ends_with, emit_string_starts_with


def _emit_strip(module: ir.Module, func_name: str, at_end: bool) -> ir.Function:
    """Emit `{i8*, i64, i8} func_name({i8*, i64, i8} str, {i8*, i64, i8} affix)`: a view of
    `str` without `affix` at its start, or at its end when `at_end`. A miss answers a view of
    all of `str`."""
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8, _, _, i64, string_type = get_string_types()
    check = (emit_string_ends_with if at_end else emit_string_starts_with)(module)
    func = ir.Function(module, ir.FunctionType(string_type, [string_type, string_type]),
                       name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "affix"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    found = builder.icmp_unsigned("!=", builder.call(check, [func.args[0], func.args[1]]),
                                  ir.Constant(i8, 0), name="found")
    zero = ir.Constant(i64, 0)
    cut = builder.select(found, string_size_i64(builder, func.args[1], name="affix_size"), zero,
                         name="cut")
    size = builder.sub(string_size_i64(builder, func.args[0], name="str_size"), cut, name="size")
    builder.ret(string_view(builder, func.args[0], zero if at_end else cut, size))
    return func


def emit_string_strip_prefix(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_strip_prefix({i8*, i64, i8} str, {i8*, i64, i8} prefix)`."""
    return _emit_strip(module, "string_strip_prefix", at_end=False)


def emit_string_strip_suffix(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_strip_suffix({i8*, i64, i8} str, {i8*, i64, i8} suffix)`."""
    return _emit_strip(module, "string_strip_suffix", at_end=True)
