"""The rows of the built-in string methods: the ONE spelling of each signature (#828).

The typecheck reads a row for the type of a call, and the back end reads it for the LLVM
signature (`llvm_value_type`). The back end emits each method of `METHOD_SPECS` itself
(`backend/runtime/string_methods.py`): `len`, `size` and `is_ascii` inline, each other
method as a function with internal linkage in the module that calls it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sushi_lang.semantics.ffi_boundary import STRING_ASCII_BIT_METHOD, STRING_BYTE_VIEW_METHOD
from sushi_lang.semantics.generics.iterators import lent_iterator
from sushi_lang.semantics.generics.tuples import tuple_ref
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.typesys import Type, BuiltinType, DynamicArrayType, IteratorType


@dataclass(frozen=True)
class MethodSpec:
    """One string method's row: the arguments after the receiver, and the return (#828).

    `indexes` holds the arguments that are an index position: each takes any integer type
    (docs/adr/0001). The emitted function takes an index as an `i64`.
    """
    name: str
    arg_types: tuple
    returns: Any
    indexes: frozenset = frozenset()

    @property
    def arg_count(self) -> int:
        return len(self.arg_types)


_S, _I64, _BOOL = BuiltinType.STRING, BuiltinType.I64, BuiltinType.BOOL

#: The mark of an index position in a row.
_IDX = object()


def _maybe(payload: Type | GenericTypeRef) -> GenericTypeRef:
    return GenericTypeRef(base_name="Maybe", type_args=(payload,))


def _spec(name: str, args: tuple, returns: Any) -> MethodSpec:
    return MethodSpec(f"string.{name}",
                      tuple(_I64 if arg is _IDX else arg for arg in args),
                      returns,
                      frozenset(at for at, arg in enumerate(args) if arg is _IDX))


# The ONE spelling of the signature of each method that the back end emits.
METHOD_SPECS = {row[0]: _spec(*row) for row in (
    ("len", (), _I64),
    ("size", (), _I64),
    ("is_ascii", (), _BOOL),
    ("trim", (), _S),
    ("tleft", (), _S),
    ("tright", (), _S),

    ("concat", (_S,), _S),
    ("strip_prefix", (_S,), _S),
    ("strip_suffix", (_S,), _S),

    ("get", (_IDX, _IDX), _maybe(_S)),

    ("split_once", (_S,), _maybe(tuple_ref((_S, _S)))),
    ("rsplit_once", (_S,), _maybe(tuple_ref((_S, _S)))),
)}

# The rows that SLIR lowers or that the call emitter writes in place: `get(i)` and the
# four producers of an iterator over the text (`TEXT_ITERATORS`), `is_empty`, `clone`,
# `as_bytes`, the byte view and the ASCII bit. `get` has a row in both tables: `get(i)` here, `get(a, b)`
# in `METHOD_SPECS`. A lookup takes the name and the argument count.
INLINE_SPECS = {row[0]: _spec(*row) for row in (
    ("is_empty", (), _BOOL),
    ("clone", (), _S),
    ("as_bytes", (), DynamicArrayType(BuiltinType.U8)),
    (STRING_BYTE_VIEW_METHOD, (_I64, _I64), _S),
    (STRING_ASCII_BIT_METHOD, (), _BOOL),
    ("get", (_IDX,), _maybe(BuiltinType.CHAR)),
    ("chars", (), IteratorType(element_type=BuiltinType.CHAR)),
    ("split", (_S,), lent_iterator(_S)),
    ("lines", (), lent_iterator(_S)),
    ("split_whitespace", (), lent_iterator(_S)),
)}

#: The symbol of each function that the back end emits for a string method, and of the
#: UTF-8 scans. Each has internal linkage, but the names stay reserved: an `unsafe
#: external` that names one is CE5013 (#472).
UTF8_COUNT = "llvm_utf8_count"
UTF8_BYTE_OFFSET = "llvm_utf8_byte_offset"
UTF8_CHAR_RANGE = "llvm_utf8_char_range"
STRING_APPEND = "string_append"
STRING_HAS_PREFIX = "string_has_prefix"
STRING_HAS_SUFFIX = "string_has_suffix"


def string_method_symbol(method_name: str) -> str:
    """The symbol of the emitted function of a method of `METHOD_SPECS`."""
    return f"string_{method_name}"


STRING_METHOD_SYMBOLS: frozenset[str] = frozenset(
    {string_method_symbol(name) for name in METHOD_SPECS}
    | {UTF8_COUNT, UTF8_BYTE_OFFSET, UTF8_CHAR_RANGE,
       STRING_APPEND, STRING_HAS_PREFIX, STRING_HAS_SUFFIX})


def _rows_of(method_name: str) -> tuple[MethodSpec, ...]:
    return tuple(spec for spec in (INLINE_SPECS.get(method_name), METHOD_SPECS.get(method_name))
                 if spec is not None)


def _arity_of(method_name: str) -> int | tuple[int, ...]:
    counts = tuple(spec.arg_count for spec in _rows_of(method_name))
    return counts[0] if len(counts) == 1 else counts


#: The argument count of each string method, from its rows. A name with two rows (`get`)
#: holds the two counts.
STRING_METHOD_ARITY = {name: _arity_of(name) for name in {**METHOD_SPECS, **INLINE_SPECS}}


def string_method_spec(method_name: str, arg_count: int) -> MethodSpec | None:
    """The row of a built-in string method called with `arg_count` arguments; None for
    another name. A name with one row answers it for any count (a miscount is CE2009, and
    the call keeps the type of the row). A name with two rows answers the row of the count,
    or None."""
    rows = _rows_of(method_name)
    if len(rows) == 1:
        return rows[0]
    return next((spec for spec in rows if spec.arg_count == arg_count), None)


def is_builtin_string_method(method_name: str) -> bool:
    """Whether a method name is a built-in string method."""
    return bool(_rows_of(method_name))
