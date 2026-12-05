"""Case Conversion String Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import ascii_of
from ..intrinsics.char_ops import emit_toupper_intrinsic, emit_tolower_intrinsic
from ..common import build_string_struct, declare_malloc
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.sushi_stdlib.src.ir_builders import IRLoopBuilder, IRStructBuilder
from sushi_lang.sushi_stdlib.src.string_helpers import emit_checked_malloc


def _emit_char_transform_loop(
    func: ir.Function,
    builder: ir.IRBuilder,
    data: ir.Value,
    size: ir.Value,
    transform_fn: ir.Function,
    malloc_fn: ir.Function,
    i8: ir.IntType,
    i32: ir.IntType,
    i64: ir.IntType,
) -> None:
    """Map each byte through transform_fn into a new owned string and return it."""
    new_data = emit_checked_malloc(builder, malloc_fn, size, name="new_data")

    exit_block = func.append_basic_block("loop_exit")

    def transform_body(body_builder: ir.IRBuilder, i: ir.Value):
        src_ptr = body_builder.gep(data, [i], name="src_ptr")
        ch = body_builder.load(src_ptr, name="ch")

        ch_i32 = body_builder.zext(ch, i32, name="ch_i32")
        transformed_i32 = body_builder.call(transform_fn, [ch_i32], name="transformed_i32")
        transformed = body_builder.trunc(transformed_i32, i8, name="transformed")

        dst_ptr = body_builder.gep(new_data, [i], name="dst_ptr")
        body_builder.store(transformed, dst_ptr)

    IRLoopBuilder.build_counting_loop(
        func, builder,
        ir.Constant(i64, 0), size,
        transform_body, i64,
        exit_block
    )

    builder = ir.IRBuilder(exit_block)
    result = build_string_struct(builder, new_data, size, owned=1,
                                 ascii=ascii_of(builder, func.args[0]), name="struct_complete")
    builder.ret(result)


def emit_string_upper(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_upper({i8*, i64, i8} str)`."""
    func_name = "string_upper"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    toupper = emit_toupper_intrinsic(module)
    malloc_fn = declare_malloc(module)

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)
    data, size = IRStructBuilder.extract_fat_pointer_fields(builder, func.args[0])

    _emit_char_transform_loop(
        func, builder, data, size, toupper, malloc_fn,
        i8, i32, i64
    )

    return func


def emit_string_lower(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_lower({i8*, i64, i8} str)`."""
    func_name = "string_lower"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    tolower = emit_tolower_intrinsic(module)
    malloc_fn = declare_malloc(module)

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)
    data, size = IRStructBuilder.extract_fat_pointer_fields(builder, func.args[0])

    _emit_char_transform_loop(
        func, builder, data, size, tolower, malloc_fn,
        i8, i32, i64
    )

    return func


def emit_string_cap(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_cap({i8*, i64, i8} str)`."""
    func_name = "string_cap"

    if func_name in module.globals:
        func = module.globals[func_name]
        if not func.is_declaration:
            return func

    i8, i8_ptr, i32, i64, string_type = get_string_types()

    malloc = declare_malloc(module)
    toupper = emit_toupper_intrinsic(module)
    tolower = emit_tolower_intrinsic(module)

    fn_ty = ir.FunctionType(string_type, [string_type])
    func = ir.Function(module, fn_ty, name=func_name)
    func.args[0].name = "str"

    entry_block = func.append_basic_block("entry")
    builder = ir.IRBuilder(entry_block)
    data, size = IRStructBuilder.extract_fat_pointer_fields(builder, func.args[0])

    new_data = emit_checked_malloc(builder, malloc, size, name="new_data")

    zero = ir.Constant(i64, 0)
    is_empty = builder.icmp_unsigned("==", size, zero, name="is_empty")
    empty_return = func.append_basic_block("empty_return")
    first_char_block = func.append_basic_block("first_char")
    builder.cbranch(is_empty, empty_return, first_char_block)

    builder = ir.IRBuilder(empty_return)
    result = build_string_struct(builder, new_data, size, owned=1,
                                 ascii=ascii_of(builder, func.args[0]), name="struct_complete")
    builder.ret(result)

    builder = ir.IRBuilder(first_char_block)
    first_ptr = builder.gep(data, [zero], name="first_ptr")
    first_ch = builder.load(first_ptr, name="first_ch")
    first_ch_i32 = builder.zext(first_ch, i32, name="first_ch_i32")
    upper_first_i32 = builder.call(toupper, [first_ch_i32], name="upper_first_i32")
    upper_first = builder.trunc(upper_first_i32, i8, name="upper_first")

    new_first_ptr = builder.gep(new_data, [zero], name="new_first_ptr")
    builder.store(upper_first, new_first_ptr)

    one = ir.Constant(i64, 1)
    loop_end_block = func.append_basic_block("loop_end")

    def lowercase_body(body_builder: ir.IRBuilder, i: ir.Value):
        src_ptr = body_builder.gep(data, [i], name="src_ptr")
        ch = body_builder.load(src_ptr, name="ch")

        ch_i32 = body_builder.zext(ch, i32, name="ch_i32")
        lower_ch_i32 = body_builder.call(tolower, [ch_i32], name="lower_ch_i32")
        lower_ch = body_builder.trunc(lower_ch_i32, i8, name="lower_ch")

        dst_ptr = body_builder.gep(new_data, [i], name="dst_ptr")
        body_builder.store(lower_ch, dst_ptr)

    IRLoopBuilder.build_counting_loop(
        func, builder, one, size,
        lowercase_body, i64, loop_end_block
    )

    builder = ir.IRBuilder(loop_end_block)
    result = build_string_struct(builder, new_data, size, owned=1,
                                 ascii=ascii_of(builder, func.args[0]), name="struct_complete")
    builder.ret(result)

    return func
