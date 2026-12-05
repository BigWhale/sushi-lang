"""The closed set of methods on a foreign `ptr` (#1086, docs/design/ffi-memory.md).

A load or a store of one width at a byte offset, a pointer read and a pointer store, an
address at an offset, a checked copy of a C string (`string | Utf8Error`), and the exact
bytes of a C string (`u8[]`). Every other method on a `ptr` stays
CE5011. The `ptr` type itself is confined to a unit that declares an `unsafe external`
block (CE5009), so these methods are too, with no gate of their own.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from sushi_lang.semantics.typesys import BuiltinType, DynamicArrayType, ForeignPtrType, Type

#: The widths a load and a store name, by the suffix of the method.
FOREIGN_PTR_WIDTHS: Mapping[str, BuiltinType] = MappingProxyType({
    ty.value: ty for ty in (
        BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64,
        BuiltinType.U8, BuiltinType.U16, BuiltinType.U32, BuiltinType.U64,
        BuiltinType.F32, BuiltinType.F64,
    )
})

#: The answer of `load_ptr`: the interned `Maybe@(ptr)`, built where the enum table is.
MAYBE_PTR = "Maybe@(ptr)"

#: The answer of `to_string`: the interned `string | Utf8Error`, built where the enum table
#: is.
CHECKED_STRING = "string | Utf8Error"


@dataclass(frozen=True)
class PtrMethod:
    """One method: its parameters after the receiver, and what it answers. The first
    parameter is the byte offset: an index position (docs/adr/0001), which takes any
    integer type and is `i64` after SLIR widens it."""
    params: tuple[Type, ...]
    returns: Type | str


def _table() -> Mapping[str, PtrMethod]:
    offset = BuiltinType.I64
    rows: dict[str, PtrMethod] = {}
    for suffix, ty in FOREIGN_PTR_WIDTHS.items():
        rows[f"load_{suffix}"] = PtrMethod((offset,), ty)
        rows[f"store_{suffix}"] = PtrMethod((offset, ty), BuiltinType.BLANK)
    rows["load_ptr"] = PtrMethod((offset,), MAYBE_PTR)
    rows["store_ptr"] = PtrMethod((offset, ForeignPtrType()), BuiltinType.BLANK)
    rows["offset"] = PtrMethod((offset,), ForeignPtrType())
    rows["to_string"] = PtrMethod((offset,), CHECKED_STRING)
    rows["to_bytes"] = PtrMethod((offset,), DynamicArrayType(base_type=BuiltinType.U8))
    return MappingProxyType(rows)


FOREIGN_PTR_METHODS = _table()

FOREIGN_PTR_METHOD_ARITY: Mapping[str, int] = MappingProxyType(
    {name: len(row.params) for name, row in FOREIGN_PTR_METHODS.items()})


