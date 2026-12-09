"""String Search Operations"""

from dataclasses import dataclass
from typing import Callable, Optional

import llvmlite.ir as ir
from sushi_lang.backend.string_layout import string_size_i64, string_view, with_string_size
from sushi_lang.backend.string_chars import emit_char_count
from sushi_lang.sushi_stdlib.src.type_definitions import (
    get_maybe_type, get_string_types, get_tuple_type,
)
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_libc
from sushi_lang.sushi_stdlib.src.results import emit_none, emit_some


def emit_find_bytes(builder: ir.IRBuilder, hay_data: ir.Value, hay_size: ir.Value,
                    needle_data: ir.Value, needle_size: ir.Value, from_: ir.Value) -> ir.Value:
    """The byte offset of the first match of the needle in the hay at or after `from_`, or -1.

    `memchr` finds the next first byte of the needle, and `memcmp` compares the rest (a
    one-byte needle needs no `memcmp`). An empty needle matches at `from_`. Each size and
    `from_` is an i64, and `from_` is not negative. The builder is at the end of its block,
    and stays at the end of the answer's block.
    """
    i64 = ir.IntType(64)
    module = builder.module
    memchr = declare_libc(module, "memchr")
    memcmp = declare_libc(module, "memcmp")
    none = ir.Constant(i64, -1)
    one = ir.Constant(i64, 1)
    last = builder.sub(hay_size, needle_size, name="last_start")
    entry = builder.block
    scan = builder.append_basic_block("find_bytes_scan")
    nonempty = builder.append_basic_block("find_bytes_nonempty")
    first = builder.append_basic_block("find_bytes_first")
    rest = builder.append_basic_block("find_bytes_rest")
    compare = builder.append_basic_block("find_bytes_compare")
    done = builder.append_basic_block("find_bytes_done")
    builder.branch(scan)

    builder.position_at_end(scan)
    pos = builder.phi(i64, name="from")
    pos.add_incoming(from_, entry)
    in_range = builder.icmp_signed("<=", pos, last, name="in_range")
    builder.cbranch(in_range, nonempty, done)

    builder.position_at_end(nonempty)
    is_empty = builder.icmp_signed("==", needle_size, ir.Constant(i64, 0), name="is_empty")
    builder.cbranch(is_empty, done, first)

    builder.position_at_end(first)
    lead = builder.zext(builder.load(needle_data, name="lead"), ir.IntType(32))
    span = builder.add(builder.sub(last, pos), one, name="span")
    hit = builder.call(memchr, [builder.gep(hay_data, [pos]), lead, span], name="hit")
    no_hit = builder.icmp_unsigned("==", hit, ir.Constant(hit.type, None), name="no_hit")
    builder.cbranch(no_hit, done, rest)

    builder.position_at_end(rest)
    at = builder.sub(builder.ptrtoint(hit, i64), builder.ptrtoint(hay_data, i64), name="at")
    after = builder.add(at, one, name="after")
    builder.cbranch(builder.icmp_signed("==", needle_size, one, name="one_byte"), done, compare)

    builder.position_at_end(compare)
    differs = builder.call(memcmp, [builder.gep(hay_data, [after]), builder.gep(needle_data, [one]),
                                    builder.sub(needle_size, one)], name="differs")
    pos.add_incoming(after, compare)
    same = builder.icmp_signed("==", differs, ir.Constant(differs.type, 0), name="same")
    builder.cbranch(same, done, scan)

    builder.position_at_end(done)
    found = builder.phi(i64, name="found")
    found.add_incoming(none, scan)
    found.add_incoming(pos, nonempty)
    found.add_incoming(none, first)
    found.add_incoming(at, rest)
    found.add_incoming(at, compare)
    return found


def emit_find_last_bytes(builder: ir.IRBuilder, hay_data: ir.Value, hay_size: ir.Value,
                         needle_data: ir.Value, needle_size: ir.Value) -> ir.Value:
    """The twin of `emit_find_bytes` that scans down from the end: the byte offset of the
    last match of a needle that is not empty, or -1. While eight or more of the starts
    `0..end` are left, one load reads the last eight, and a word with no first byte of the
    needle (the "has a zero byte" test) is skipped. A word with one, and the last starts
    below eight, are read one byte at a time, and `memcmp` compares the rest at each first
    byte. Each load is inside `0..hay_size`. The builder stays at the end of the answer's
    block."""
    i64 = ir.IntType(64)
    zero, one, eight = (ir.Constant(i64, n) for n in (0, 1, 8))
    low, high = ir.Constant(i64, 0x0101010101010101), ir.Constant(i64, 0x8080808080808080)
    first = builder.load(needle_data, name="first")
    pattern = builder.mul(builder.zext(first, i64), low, name="pattern")
    start_end = builder.add(builder.sub(hay_size, needle_size), one, name="start_end")
    entry = builder.block
    window, wide, scan, lead, compare, below, done = (
        builder.append_basic_block(f"find_last_bytes_{name}")
        for name in ("window", "wide", "scan", "lead", "compare", "below", "done"))
    builder.branch(window)

    builder.position_at_end(window)
    end = builder.phi(i64, name="end")
    top = builder.sub(end, one, name="top")
    builder.cbranch(builder.icmp_signed(">=", end, eight), wide, scan)

    builder.position_at_end(wide)
    floor = builder.sub(end, eight, name="floor")
    word = builder.load(builder.bitcast(builder.gep(hay_data, [floor]), i64.as_pointer()),
                        name="word", align=1)
    marked = builder.xor(word, pattern, name="marked")
    zeros = builder.and_(builder.and_(builder.sub(marked, low), builder.not_(marked)), high)
    builder.cbranch(builder.icmp_unsigned("==", zeros, zero, name="no_first"), window, scan)

    builder.position_at_end(scan)
    pos = builder.phi(i64, name="at")
    stop = builder.phi(i64, name="stop")
    builder.cbranch(builder.icmp_signed(">=", pos, stop), lead, below)

    builder.position_at_end(lead)
    byte = builder.load(builder.gep(hay_data, [pos]), name="byte")
    before = builder.sub(pos, one, name="before")
    builder.cbranch(builder.icmp_unsigned("==", byte, first, name="lead_hit"), compare, scan)

    builder.position_at_end(compare)
    differs = builder.call(declare_libc(builder.module, "memcmp"), [
        builder.gep(hay_data, [builder.add(pos, one)]), builder.gep(needle_data, [one]),
        builder.sub(needle_size, one)], name="differs")
    builder.cbranch(builder.icmp_signed("==", differs, ir.Constant(differs.type, 0)), done, scan)

    builder.position_at_end(below)
    builder.cbranch(builder.icmp_signed(">", stop, zero, name="more"), window, done)

    for phi, incoming in ((end, ((start_end, entry), (floor, wide), (stop, below))),
                          (pos, ((top, window), (top, wide), (before, lead), (before, compare))),
                          (stop, ((zero, window), (floor, wide), (stop, lead), (stop, compare)))):
        for value, block in incoming:
            phi.add_incoming(value, block)
    builder.position_at_end(done)
    found = builder.phi(i64, name="found_last")
    found.add_incoming(ir.Constant(i64, -1), below)
    found.add_incoming(pos, compare)
    return found


def _emit_affix_check(module: ir.Module, func_name: str, at_end: bool) -> ir.Function:
    """Emit `i8 func_name({i8*, i64, i8} str, {i8*, i64, i8} affix)`: one `memcmp` of the affix
    with the start of `str`, or with its end when `at_end`. An empty affix matches with no
    `memcmp`."""
    func = _defined(module, func_name)
    if func is not None:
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


def emit_string_starts_with(module: ir.Module) -> ir.Function:
    """Emit `i8 string_starts_with({i8*, i64, i8} str, {i8*, i64, i8} prefix)`."""
    return _emit_affix_check(module, "string_starts_with", at_end=False)


def emit_string_ends_with(module: ir.Module) -> ir.Function:
    """Emit `i8 string_ends_with({i8*, i64, i8} str, {i8*, i64, i8} suffix)`."""
    return _emit_affix_check(module, "string_ends_with", at_end=True)


_Found = Callable[[ir.IRBuilder, "_Scan", ir.Value], None]
_Match = Callable[[ir.IRBuilder, "_Scan"], tuple[ir.Value, ir.Value]]
_Exhausted = Callable[[ir.IRBuilder, Optional[ir.Value]], None]


@dataclass(frozen=True)
class _Scan:
    """The values of one search that a hook can read."""

    string: ir.Value
    str_data: ir.Value
    str_size: ir.Value
    needle_size: ir.Value
    at: ir.Value
    carry: Optional[ir.PhiInstr]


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
    on_exhausted: _Exhausted,
    on_found: Optional[_Found] = None,
    on_match: Optional[_Match] = None,
    carry: Optional[tuple[str, ir.Constant]] = None,
    reverse: bool = False,
) -> ir.Function:
    """Emit `return_type func_name({i8*, i64, i8} str, {i8*, i64, i8} needle)` over `emit_find_bytes`.

    `on_found` gets the byte offset of the first match, or of the last match in `reverse`
    (`emit_find_last_bytes`); an empty needle is a match at the start of the scan (the end
    in `reverse`). `on_match` continues the search at the position it gives, with the next
    `carry` value, and an empty needle goes to `on_exhausted` with the initial `carry`. Give
    exactly one of the two, and `on_found` in `reverse`. The outer loop starts each search;
    the inner loop is the scan of `emit_find_bytes`.
    """
    if (on_found is None) == (on_match is None) or (reverse and on_found is None):
        raise ValueError("_emit_search takes one of on_found and on_match; reverse takes on_found")

    _i8, _i8_ptr, _, i64, string_type = get_string_types()

    func = ir.Function(module, ir.FunctionType(return_type, [string_type, string_type]),
                       name=func_name)
    func.args[0].name = "str"
    func.args[1].name = "needle"

    entry_block = func.append_basic_block("entry")
    empty_needle_check = func.append_basic_block("empty_needle_check")
    size_check_block = func.append_basic_block("size_check")
    outer_loop_cond = func.append_basic_block("outer_loop_cond")
    match_block = func.append_basic_block("match")
    exhausted_block = func.append_basic_block("exhausted")
    if on_found is not None:
        found_block = func.append_basic_block("found")
        not_found_block = func.append_basic_block("not_found")
        empty_block = found_block
    else:
        empty_block = exhausted_block

    builder = ir.IRBuilder(entry_block)
    str_data = builder.extract_value(func.args[0], 0, name="str_data")
    str_size = string_size_i64(builder, func.args[0], name="str_size")
    needle_data = builder.extract_value(func.args[1], 0, name="needle_data")
    needle_size = string_size_i64(builder, func.args[1], name="needle_size")
    builder.branch(empty_needle_check)

    builder = ir.IRBuilder(empty_needle_check)
    is_empty = builder.icmp_unsigned("==", needle_size, ir.Constant(i64, 0), name="is_empty")
    builder.cbranch(is_empty, empty_block, size_check_block)

    builder = ir.IRBuilder(size_check_block)
    size_ok = builder.icmp_unsigned("<=", needle_size, str_size, name="size_ok")
    builder.cbranch(size_ok, outer_loop_cond, exhausted_block)

    builder = ir.IRBuilder(outer_loop_cond)
    pos_phi = builder.phi(i64, name="pos")
    pos_phi.add_incoming(ir.Constant(i64, 0), size_check_block)
    carry_phi = None
    if carry is not None:
        carry_name, carry_initial = carry
        carry_phi = builder.phi(i64, name=carry_name)
        carry_phi.add_incoming(carry_initial, size_check_block)
    if reverse:
        at = emit_find_last_bytes(builder, str_data, str_size, needle_data, needle_size)
    else:
        at = emit_find_bytes(builder, str_data, str_size, needle_data, needle_size, pos_phi)
    scan = _Scan(func.args[0], str_data, str_size, needle_size, at, carry_phi)
    hit = builder.icmp_signed(">=", at, ir.Constant(i64, 0), name="hit")
    miss_block = builder.block
    builder.cbranch(hit, match_block, exhausted_block)

    builder = ir.IRBuilder(match_block)
    if on_match is not None:
        next_pos, next_carry = on_match(builder, scan)
        pos_phi.add_incoming(next_pos, match_block)
        if carry_phi is not None:
            carry_phi.add_incoming(next_carry, match_block)
        builder.branch(outer_loop_cond)
    else:
        builder.branch(found_block)

    builder = ir.IRBuilder(exhausted_block)
    final_carry = None
    if carry_phi is not None:
        final_carry = builder.phi(i64, name=f"final_{carry_phi.name}")
        if empty_block is exhausted_block:
            final_carry.add_incoming(carry_initial, empty_needle_check)
        final_carry.add_incoming(carry_initial, size_check_block)
        final_carry.add_incoming(carry_phi, miss_block)
    if on_found is None:
        on_exhausted(builder, final_carry)
        return func
    builder.branch(not_found_block)

    builder = ir.IRBuilder(found_block)
    found_at = builder.phi(i64, name="found_at")
    found_at.add_incoming(str_size if reverse else ir.Constant(i64, 0), empty_needle_check)
    found_at.add_incoming(at, match_block)
    on_found(builder, scan, found_at)

    builder = ir.IRBuilder(not_found_block)
    on_exhausted(builder, None)
    return func


def _ret_maybe_some(builder: ir.IRBuilder, maybe_type: ir.LiteralStructType, value: ir.Value) -> None:
    builder.ret(emit_some(builder, maybe_type, value))


def _ret_maybe_none(builder: ir.IRBuilder, maybe_type: ir.LiteralStructType) -> None:
    builder.ret(emit_none(builder, maybe_type))


def emit_string_contains(module: ir.Module) -> ir.Function:
    """Emit `i8 string_contains({i8*, i64, i8} str, {i8*, i64, i8} needle)`."""
    func = _defined(module, "string_contains")
    if func is not None:
        return func
    i8 = ir.IntType(8)
    return _emit_search(
        module, "string_contains", i8,
        on_found=lambda builder, _scan, _at: builder.ret(ir.Constant(i8, 1)),
        on_exhausted=lambda builder, _carried: builder.ret(ir.Constant(i8, 0)),
    )


def _emit_string_find_at(module: ir.Module, func_name: str, reverse: bool) -> ir.Function:
    """Emit a search that answers the CHARACTER index of its match as `Maybe@(i64)`."""
    func = _defined(module, func_name)
    if func is not None:
        return func
    maybe_type = get_maybe_type(ir.IntType(64))

    def on_found(builder: ir.IRBuilder, scan: _Scan, at: ir.Value) -> None:
        prefix = with_string_size(builder, scan.string, at, name="prefix")
        _ret_maybe_some(builder, maybe_type, emit_char_count(builder, prefix))

    return _emit_search(
        module, func_name, maybe_type,
        on_found=on_found,
        on_exhausted=lambda builder, _carried: _ret_maybe_none(builder, maybe_type),
        reverse=reverse,
    )


def emit_string_find(module: ir.Module) -> ir.Function:
    """Emit `{i32, [1 x i64]} string_find({i8*, i64, i8} str, {i8*, i64, i8} needle)`."""
    return _emit_string_find_at(module, "string_find", reverse=False)


def emit_string_find_last(module: ir.Module) -> ir.Function:
    """Emit `{i32, [1 x i64]} string_find_last({i8*, i64, i8} str, {i8*, i64, i8} needle)`."""
    return _emit_string_find_at(module, "string_find_last", reverse=True)


def emit_string_count(module: ir.Module) -> ir.Function:
    """Emit `i64 string_count({i8*, i64, i8} str, {i8*, i64, i8} needle)`; matches do not overlap."""
    func = _defined(module, "string_count")
    if func is not None:
        return func
    i64 = ir.IntType(64)

    def on_match(builder: ir.IRBuilder, scan: _Scan) -> tuple[ir.Value, ir.Value]:
        if scan.carry is None:
            raise ValueError("string_count carries a count")
        count_incremented = builder.add(scan.carry, ir.Constant(i64, 1), name="count_incremented")
        pos_skip = builder.add(scan.at, scan.needle_size, name="pos_skip")
        return pos_skip, count_incremented

    return _emit_search(
        module, "string_count", ir.IntType(64),
        on_match=on_match,
        carry=("count", ir.Constant(i64, 0)),
        on_exhausted=_ret_carried,
    )


def _ret_carried(builder: ir.IRBuilder, carried: Optional[ir.Value]) -> None:
    if carried is None:
        raise ValueError("string_count carries a count")
    builder.ret(carried)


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
        on_exhausted=lambda builder, _carried: _ret_maybe_none(builder, maybe_type),
        reverse=reverse,
    )


def emit_string_split_once(module: ir.Module) -> ir.Function:
    """Emit `Maybe<(string, string)> string_split_once(string str, string needle)`."""
    return _emit_string_split_at(module, "string_split_once", reverse=False)


def emit_string_rsplit_once(module: ir.Module) -> ir.Function:
    """Emit `Maybe<(string, string)> string_rsplit_once(string str, string needle)`."""
    return _emit_string_split_at(module, "string_rsplit_once", reverse=True)
