"""String Slice Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_view
from sushi_lang.backend.string_chars import emit_char_range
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
