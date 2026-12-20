"""Trim String Operations"""

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64, string_view
from sushi_lang.sushi_stdlib.src.type_definitions import get_string_types
from sushi_lang.backend.memory.allocas import entry_alloca


def _branch_on_space(builder: ir.IRBuilder, data: ir.Value, in_bounds: ir.Value,
                     index: ir.Value, more: ir.Block, done: ir.Block) -> None:
    """Branch to `more` when `in_bounds` holds and the byte `data[index]` is white space (9 to
    13, or 32: the C `isspace` set), else to `done`. The byte is loaded only in bounds."""
    i8 = ir.IntType(8)
    load_block = builder.function.append_basic_block(f"{builder.block.name}_byte")
    builder.cbranch(in_bounds, load_block, done)
    builder.position_at_end(load_block)
    byte = builder.load(builder.gep(data, [index], name="char_ptr"), name="char_byte")
    is_space = builder.icmp_unsigned("==", byte, ir.Constant(i8, 32), name="is_space")
    is_control = builder.icmp_unsigned("<=", builder.sub(byte, ir.Constant(i8, 9)),
                                       ir.Constant(i8, 4), name="is_control_space")
    builder.cbranch(builder.or_(is_space, is_control, name="is_ws"), more, done)


def _emit_trim(module: ir.Module, func_name: str, left: bool, right: bool) -> ir.Function:
    """Emit `{i8*, i64, i8} func_name({i8*, i64, i8} str)`: a view of `str` without the white
    space at its start (`left`) and at its end (`right`)."""
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func

    _, _, _, i64, string_type = get_string_types()
    func = ir.Function(module, ir.FunctionType(string_type, [string_type]), name=func_name)
    func.args[0].name = "str"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    data = builder.extract_value(func.args[0], 0, name="data")
    start_ptr = entry_alloca(builder, i64, name="start_ptr")
    end_ptr = entry_alloca(builder, i64, name="end_ptr")
    builder.store(ir.Constant(i64, 0), start_ptr)
    builder.store(string_size_i64(builder, func.args[0], name="size"), end_ptr)

    def walk(side: str, step: int) -> None:
        cond = func.append_basic_block(f"{side}_loop_cond")
        body = func.append_basic_block(f"{side}_loop_body")
        done = func.append_basic_block(f"{side}_done")
        builder.branch(cond)
        builder.position_at_end(cond)
        start = builder.load(start_ptr, name="start")
        end = builder.load(end_ptr, name="end")
        index = start if step > 0 else builder.sub(end, ir.Constant(i64, 1), name="char_idx")
        in_bounds = builder.icmp_signed("<", start, end, name="in_bounds")
        _branch_on_space(builder, data, in_bounds, index, body, done)
        builder.position_at_end(body)
        moved, advance = (start_ptr, builder.add) if step > 0 else (end_ptr, builder.sub)
        builder.store(advance(builder.load(moved), ir.Constant(i64, 1), flags=("nuw", "nsw")), moved)
        builder.branch(cond)
        builder.position_at_end(done)

    if left:
        walk("left", 1)
    if right:
        walk("right", -1)
    start = builder.load(start_ptr, name="final_start")
    size = builder.sub(builder.load(end_ptr, name="final_end"), start, name="new_size")
    builder.ret(string_view(builder, func.args[0], start, size))
    return func


def emit_string_tleft(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_tleft({i8*, i64, i8} str)`."""
    return _emit_trim(module, "string_tleft", left=True, right=False)


def emit_string_tright(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_tright({i8*, i64, i8} str)`."""
    return _emit_trim(module, "string_tright", left=False, right=True)


def emit_string_trim(module: ir.Module) -> ir.Function:
    """Emit `{i8*, i64, i8} string_trim({i8*, i64, i8} str)`."""
    return _emit_trim(module, "string_trim", left=True, right=True)
