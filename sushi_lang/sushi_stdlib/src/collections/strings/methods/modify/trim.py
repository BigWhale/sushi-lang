"""String Strip Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64, string_view
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_libc


def _emit_affix_check(module: ir.Module, at_end: bool) -> ir.Function:
    """Emit `i8 string_has_prefix({i8*, i64, i8} str, {i8*, i64, i8} affix)`, or
    `string_has_suffix` when `at_end`: one `memcmp` of the affix with the start of `str`, or
    with its end. An empty affix matches with no `memcmp`."""
    func_name = "string_has_suffix" if at_end else "string_has_prefix"
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func
    i8, _i8_ptr, _, i64, string_type = get_string_types()
    func = ir.Function(module, ir.FunctionType(i8, [string_type, string_type]), name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "affix"
    builder = ir.IRBuilder(func.append_basic_block("entry"))
    sized = func.append_basic_block("sized")
    compare = func.append_basic_block("compare")
    too_long = func.append_basic_block("too_long")
    empty_affix = func.append_basic_block("empty_affix")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    affix_size = string_size_i64(builder, func.args[1], name="affix_size")
    builder.cbranch(builder.icmp_unsigned("==", affix_size, ir.Constant(i64, 0), name="no_affix"),
                    empty_affix, sized)

    builder.position_at_end(sized)
    size_ok = builder.icmp_unsigned("<=", affix_size, str_size, name="size_ok")
    builder.cbranch(size_ok, compare, too_long)

    builder.position_at_end(compare)
    offset = builder.sub(str_size, affix_size) if at_end else ir.Constant(i64, 0)
    window = builder.gep(builder.extract_value(func.args[0], 0), [offset], name="window")
    differs = builder.call(declare_libc(module, "memcmp"),
                           [window, builder.extract_value(func.args[1], 0), affix_size])
    builder.ret(builder.zext(builder.icmp_signed("==", differs, ir.Constant(differs.type, 0)), i8))

    builder.position_at_end(too_long)
    builder.ret(ir.Constant(i8, 0))

    builder.position_at_end(empty_affix)
    builder.ret(ir.Constant(i8, 1))
    return func


def _emit_strip(module: ir.Module, func_name: str, at_end: bool) -> ir.Function:
    """Emit `{i8*, i64, i8} func_name({i8*, i64, i8} str, {i8*, i64, i8} affix)`: a view of
    `str` without `affix` at its start, or at its end when `at_end`. A miss answers a view of
    all of `str`."""
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    i8, _, _, i64, string_type = get_string_types()
    check = _emit_affix_check(module, at_end)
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
