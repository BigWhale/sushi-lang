"""String Search Operations"""

from dataclasses import dataclass
from typing import Callable, Optional

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64, string_view
from sushi_lang.backend.runtime.text_scan import emit_find_bytes, emit_find_last_bytes
from sushi_lang.sushi_stdlib.src.type_definitions import (
    get_maybe_type, get_string_types, get_tuple_type,
)
from sushi_lang.sushi_stdlib.src.results import emit_none, emit_some


_Found = Callable[[ir.IRBuilder, "_Scan", ir.Value], None]
_Exhausted = Callable[[ir.IRBuilder], None]


@dataclass(frozen=True)
class _Scan:
    """The values of one search that a hook can read."""

    string: ir.Value
    str_size: ir.Value
    needle_size: ir.Value


def _defined(module: ir.Module, func_name: str) -> Optional[ir.Function]:
    func = module.globals.get(func_name)
    if isinstance(func, ir.Function) and not func.is_declaration:
        return func
    return None


def _emit_search(
    module: ir.Module,
    func_name: str,
    return_type: ir.Type,
    *,
    on_found: _Found,
    on_exhausted: _Exhausted,
    reverse: bool,
) -> ir.Function:
    """Emit `return_type func_name({i8*, i64, i8} str, {i8*, i64, i8} needle)` over `emit_find_bytes`.

    `on_found` gets the byte offset of the first match, or of the last match in `reverse`
    (`emit_find_last_bytes`); an empty needle is a match at the start of the string (the end
    in `reverse`). `on_exhausted` answers when there is no match.
    """
    _i8, _i8_ptr, _, i64, string_type = get_string_types()

    func = ir.Function(module, ir.FunctionType(return_type, [string_type, string_type]),
                       name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "needle"

    builder = ir.IRBuilder(func.append_basic_block("entry"))
    size_check_block = func.append_basic_block("size_check")
    search_block = func.append_basic_block("search")
    found_block = func.append_basic_block("found")
    exhausted_block = func.append_basic_block("exhausted")

    zero = ir.Constant(i64, 0)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    needle_data = builder.extract_value(func.args[1], 0, name="needle_data")
    needle_size = string_size_i64(builder, func.args[1], name="needle_size")
    is_empty = builder.icmp_unsigned("==", needle_size, zero, name="is_empty")
    entry_block = builder.block
    builder.cbranch(is_empty, found_block, size_check_block)

    builder.position_at_end(size_check_block)
    size_ok = builder.icmp_unsigned("<=", needle_size, str_size, name="size_ok")
    builder.cbranch(size_ok, search_block, exhausted_block)

    builder.position_at_end(search_block)
    if reverse:
        at = emit_find_last_bytes(builder, str_data, str_size, needle_data, needle_size)
    else:
        at = emit_find_bytes(builder, str_data, str_size, needle_data, needle_size, zero)
    hit = builder.icmp_signed(">=", at, zero, name="hit")
    searched_block = builder.block
    builder.cbranch(hit, found_block, exhausted_block)

    builder.position_at_end(found_block)
    found_at = builder.phi(i64, name="found_at")
    found_at.add_incoming(str_size if reverse else zero, entry_block)
    found_at.add_incoming(at, searched_block)
    on_found(builder, _Scan(func.args[0], str_size, needle_size), found_at)

    builder.position_at_end(exhausted_block)
    on_exhausted(builder)
    return func


def _ret_maybe_some(builder: ir.IRBuilder, maybe_type: ir.LiteralStructType, value: ir.Value) -> None:
    builder.ret(emit_some(builder, maybe_type, value))


def _ret_maybe_none(builder: ir.IRBuilder, maybe_type: ir.LiteralStructType) -> None:
    builder.ret(emit_none(builder, maybe_type))


def _emit_string_split_at(module: ir.Module, func_name: str, reverse: bool) -> ir.Function:
    """Emit a search that answers the two parts around its match as `Maybe@((string, string))`.

    Each part is a view of the receiver: no copy, the owned bit clear, and the ASCII bit of
    the receiver. The separator is in neither part. An empty separator matches at the start
    of the scan: at byte 0 forward, and at the end of the string in `reverse`.
    """
    func = _defined(module, func_name)
    if func is not None:
        return func
    _i8, _i8_ptr, _, _i64, string_type = get_string_types()
    pair_type = get_tuple_type([string_type, string_type])
    maybe_type = get_maybe_type(pair_type)

    def on_found(builder: ir.IRBuilder, scan: _Scan, at: ir.Value) -> None:
        after = builder.add(at, scan.needle_size, name="after")
        head = string_view(builder, scan.string, ir.Constant(at.type, 0), at, name="head")
        tail = string_view(builder, scan.string, after,
                           builder.sub(scan.str_size, after, name="tail_size"), name="tail")
        pair = builder.insert_value(ir.Constant(pair_type, ir.Undefined), head, 0)
        pair = builder.insert_value(pair, tail, 1, name="parts")
        _ret_maybe_some(builder, maybe_type, pair)

    return _emit_search(
        module, func_name, maybe_type,
        on_found=on_found,
        on_exhausted=lambda builder: _ret_maybe_none(builder, maybe_type),
        reverse=reverse,
    )


def emit_string_split_once(module: ir.Module) -> ir.Function:
    """Emit `Maybe<(string, string)> string_split_once(string str, string needle)`."""
    return _emit_string_split_at(module, "string_split_once", reverse=False)


def emit_string_rsplit_once(module: ir.Module) -> ir.Function:
    """Emit `Maybe<(string, string)> string_rsplit_once(string str, string needle)`."""
    return _emit_string_split_at(module, "string_rsplit_once", reverse=True)
