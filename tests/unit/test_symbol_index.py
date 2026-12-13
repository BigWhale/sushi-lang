"""The extension table and the perk implementation table find a method by its symbol (#1535).

The SLIR verifier finds the declaration of each direct callee by its symbol, and the SLIR
lowering finds the implementation that holds a perk method. Both read an index of the
table, so N copies of one method name cost O(N), not O(N^2). The index is made again when
the table changes, and it gives the record that a walk in the order of the table gives:
the first record wins. These tests build the tables by hand; they do not run the compiler.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from types import CodeType
from typing import Iterator

from sushi_lang.semantics.ast import Block, ExtendWithDef, FuncDef
from sushi_lang.semantics.generics.name_mangling import method_symbol
from sushi_lang.semantics.passes.collect.functions import ExtensionMethod, ExtensionTable
from sushi_lang.semantics.passes.collect.perks import HeldImpl, PerkImplementationTable
from sushi_lang.semantics.slir.lower_signature import perk_impl_of
from sushi_lang.semantics.slir.verify_calls import _perk_params, extension_of
from sushi_lang.semantics.typesys import BuiltinType, StructType

I32 = BuiltinType.I32
N = 200


def _struct(name: str) -> StructType:
    return StructType(name=name, fields=(("value", I32),))


def _ext(target: StructType, name: str, unit: str = "main", **kw) -> ExtensionMethod:
    return ExtensionMethod(target_type=target, name=name, ret_type=I32, unit_name=unit, **kw)


def _symbol(record: ExtensionMethod) -> str:
    return method_symbol(record.target_type, record.name, record.unit_name,
                         record.method_type_args)


def _func(name: str) -> FuncDef:
    return FuncDef(loc=None, name=name, params=[], ret=I32, body=Block(loc=None, statements=[]))


def _impl(target: StructType, *methods: FuncDef, perk: str = "P", copy_of=None) -> ExtendWithDef:
    return ExtendWithDef(loc=None, target_type=target, perk_name=perk, methods=list(methods),
                         copy_of=copy_of)


@contextmanager
def _calls(code: CodeType) -> Iterator[list[int]]:
    """Count the calls of the function whose code is `code`."""
    count = [0]

    def profile(frame, event, _arg):
        if event == "call" and frame.f_code is code:
            count[0] += 1

    previous = sys.getprofile()
    sys.setprofile(profile)
    try:
        yield count
    finally:
        sys.setprofile(previous)


# The extension table.

def test_an_extension_is_found_by_its_symbol():
    table = ExtensionTable()
    record = _ext(_struct("Box"), "get")
    table.add_method(record)
    assert table.by_symbol("get", _symbol(record)) is record
    assert table.by_symbol("get", "no_such_symbol") is None


def test_the_name_is_part_of_the_key():
    first, second = _ext(_struct("A_b"), "c"), _ext(_struct("A"), "b_c")
    assert _symbol(first) == _symbol(second)
    table = ExtensionTable()
    table.add_method(first)
    table.add_method(second)
    assert table.by_symbol("c", _symbol(first)) is first
    assert table.by_symbol("b_c", _symbol(second)) is second


def test_a_method_filed_after_a_lookup_is_found():
    table = ExtensionTable()
    table.add_method(_ext(_struct("S0"), "get"))
    assert table.by_symbol("get", _symbol(_ext(_struct("S1"), "get"))) is None
    late = _ext(_struct("S1"), "get")
    table.add_method(late)
    assert table.by_symbol("get", _symbol(late)) is late


def test_a_replaced_record_gives_its_replacement():
    table = ExtensionTable()
    old = _ext(_struct("Box"), "get")
    table.add_method(old)
    assert table.by_symbol("get", _symbol(old)) is old
    new = _ext(_struct("Box"), "get", is_public=True)
    table.add_method(new)
    assert table.by_symbol("get", _symbol(new)) is new


def test_a_method_generic_copy_is_found_and_a_record_by_type_comes_first():
    table = ExtensionTable()
    copy = _ext(_struct("Box"), "map", method_type_args=(I32,))
    table.add_method_generic_copy(copy)
    assert table.by_symbol("map", _symbol(copy)) is copy
    by_type = _ext(_struct("Box"), "map", method_type_args=(I32,))
    table.add_method(by_type)
    assert table.by_symbol("map", _symbol(copy)) is by_type


def test_extension_of_builds_each_symbol_once_for_n_copies():
    table = ExtensionTable()
    records = [_ext(_struct(f"S{i}"), "get") for i in range(N)]
    for record in records:
        table.add_method(record)
    symbols = [_symbol(record) for record in records]
    with _calls(method_symbol.__code__) as count:
        for record, symbol in zip(records, symbols, strict=True):
            assert extension_of(table, symbol, "get") is record
    assert count[0] <= 2 * N


# The perk implementation table.

def _perk_table(n: int) -> tuple[PerkImplementationTable, list[FuncDef]]:
    table = PerkImplementationTable()
    methods = []
    for i in range(n):
        method = _func("get")
        table.register(_impl(_struct(f"S{i}"), method), f"S{i}")
        methods.append(method)
    return table, methods


def test_a_perk_method_is_found_by_its_symbol():
    table, methods = _perk_table(2)
    held = table.method_by_symbol("get", method_symbol(_struct("S1"), "get", None))
    assert held is not None and held.method is methods[1]
    assert table.method_by_symbol("other", method_symbol(_struct("S1"), "get", None)) is None


def test_the_holder_of_a_perk_method_is_found():
    table, methods = _perk_table(2)
    assert perk_impl_of(methods[1], table).target_type == _struct("S1")
    assert perk_impl_of(_func("get"), table) is None


def test_a_perk_method_registered_after_a_lookup_is_found():
    table, _ = _perk_table(1)
    symbol = method_symbol(_struct("S1"), "get", None)
    assert table.method_by_symbol("get", symbol) is None
    method = _func("get")
    table.register(_impl(_struct("S1"), method), "S1")
    assert table.method_by_symbol("get", symbol).method is method
    assert perk_impl_of(method, table) is not None


def test_a_cut_and_a_default_are_found_after_a_lookup():
    template = _impl(_struct("Box"))
    header = _impl(_struct("Box_i32"), copy_of=template)
    table = PerkImplementationTable()
    table.register(header, "Box_i32")
    symbol = method_symbol(_struct("Box_i32"), "get", None)
    assert table.method_by_symbol("get", symbol) is None
    cut = _func("get")
    assert table.register_cut(_impl(_struct("Box_i32"), cut, copy_of=template), "Box_i32")
    assert table.method_by_symbol("get", symbol).method is cut
    default = _func("size")
    assert table.register_defaults(_impl(_struct("Box_i32"), default), "Box_i32")
    held = table.method_by_symbol("size", method_symbol(_struct("Box_i32"), "size", None))
    assert held.method is default and held.held.is_default
    assert perk_impl_of(default, table) is not None


def test_a_replaced_implementation_drops_its_methods():
    table, methods = _perk_table(1)
    assert perk_impl_of(methods[0], table) is not None
    method = _func("get")
    table.replace(_impl(_struct("S0"), method), "S0")
    assert perk_impl_of(methods[0], table) is None
    assert table.method_by_symbol(
        "get", method_symbol(_struct("S0"), "get", None)).method is method


def test_an_overlay_does_not_share_the_index():
    table, _ = _perk_table(1)
    symbol = method_symbol(_struct("S1"), "get", None)
    assert table.method_by_symbol("get", symbol) is None
    overlay = table.detached()
    method = _func("get")
    overlay.register(_impl(_struct("S1"), method), "S1")
    assert overlay.method_by_symbol("get", symbol).method is method
    assert table.method_by_symbol("get", symbol) is None


def test_perk_lookups_walk_each_implementation_once_for_n_copies():
    table, methods = _perk_table(N)
    symbols = [method_symbol(_struct(f"S{i}"), "get", None) for i in range(N)]
    with _calls(HeldImpl.__init__.__code__) as count:
        for method, symbol in zip(methods, symbols, strict=True):
            assert _perk_params(table, symbol, "get") is not None
            assert perk_impl_of(method, table) is not None
    assert count[0] <= 2 * N
