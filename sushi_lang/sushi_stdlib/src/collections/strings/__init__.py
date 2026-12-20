"""String Library Main Coordinator"""

from typing import Any
from dataclasses import dataclass
import llvmlite.ir as ir
from llvmlite import binding as llvm

from sushi_lang.semantics.ffi_boundary import STRING_BYTE_VIEW_METHOD
from sushi_lang.semantics.generics.iterators import lent_iterator
from sushi_lang.semantics.generics.tuples import tuple_ref
from sushi_lang.semantics.generics.types import GenericTypeRef
from sushi_lang.semantics.typesys import Type, BuiltinType, DynamicArrayType, IteratorType

from sushi_lang.backend.runtime.text_scan import emit_utf8_char_range_intrinsic, emit_utf8_count_intrinsic

from .methods.basic import (
    emit_string_size,
    emit_string_len,
    emit_string_is_ascii,
    emit_string_concat,
    emit_string_append,
)
from .methods.convert import emit_string_join, emit_string_to_bytes
from .methods.case import (
    emit_string_upper,
    emit_string_lower,
    emit_string_cap,
)
from .methods.search import (
    emit_string_starts_with,
    emit_string_ends_with,
    emit_string_contains,
    emit_string_find,
    emit_string_find_last,
    emit_string_count,
    emit_string_split_once,
    emit_string_rsplit_once,
)
from .methods.trim import (
    emit_string_trim,
    emit_string_tleft,
    emit_string_tright,
)
from .methods.slice import (
    emit_string_get,
    emit_string_sleft,
    emit_string_sright,
)
from .methods.modify import (
    emit_string_replace,
    emit_string_reverse,
    emit_string_repeat,
    emit_string_pad_left,
    emit_string_pad_right,
    emit_string_strip_prefix,
    emit_string_strip_suffix,
)
from .methods.parse import (
    emit_string_to_i32,
    emit_string_to_i64,
    emit_string_to_f64,
)


@dataclass(frozen=True)
class MethodSpec:
    """One string method's row: the arguments after the receiver, and the return (#828).

    The return-type reader and the back end both read this row, and the back end turns
    each Sushi type into its LLVM type through `llvm_value_type`.

    `indexes` holds the arguments that are an index position: each takes any integer type
    (docs/adr/0001). The generated function takes an index and a count as an `i64`.
    `counts` holds the index positions that are a count of the result: the i64 maximum traps.
    """
    name: str
    arg_types: tuple
    returns: Any
    indexes: frozenset = frozenset()
    counts: frozenset = frozenset()

    @property
    def arg_count(self) -> int:
        return len(self.arg_types)


_S, _I32, _I64, _BOOL = BuiltinType.STRING, BuiltinType.I32, BuiltinType.I64, BuiltinType.BOOL

#: The mark of an index position in a row, and of an index position that is a count.
_IDX = object()
_COUNT = object()


def _maybe(payload: Type | GenericTypeRef) -> GenericTypeRef:
    return GenericTypeRef(base_name="Maybe", type_args=(payload,))


def _spec(name: str, args: tuple, returns: Any) -> MethodSpec:
    return MethodSpec(f"string.{name}",
                      tuple(_I64 if arg in (_IDX, _COUNT) else arg for arg in args),
                      returns,
                      frozenset(at for at, arg in enumerate(args) if arg in (_IDX, _COUNT)),
                      frozenset(at for at, arg in enumerate(args) if arg is _COUNT))


# The ONE spelling of every string method's signature.
METHOD_SPECS = {row[0]: _spec(*row) for row in (
    ("len", (), _I64),
    ("size", (), _I64),
    ("is_ascii", (), _BOOL),
    ("upper", (), _S),
    ("lower", (), _S),
    ("cap", (), _S),
    ("trim", (), _S),
    ("tleft", (), _S),
    ("tright", (), _S),
    ("to_bytes", (), DynamicArrayType(BuiltinType.U8)),
    ("reverse", (), _S),

    ("concat", (_S,), _S),
    ("contains", (_S,), _BOOL),
    ("find", (_S,), _maybe(_I64)),
    ("find_last", (_S,), _maybe(_I64)),
    ("count", (_S,), _I64),
    ("starts_with", (_S,), _BOOL),
    ("ends_with", (_S,), _BOOL),
    ("strip_prefix", (_S,), _S),
    ("strip_suffix", (_S,), _S),

    ("sleft", (_IDX,), _S),
    ("sright", (_IDX,), _S),
    ("repeat", (_COUNT,), _S),

    ("get", (_IDX, _IDX), _maybe(_S)),

    ("split_once", (_S,), _maybe(tuple_ref((_S, _S)))),
    ("rsplit_once", (_S,), _maybe(tuple_ref((_S, _S)))),
    ("join", (DynamicArrayType(_S),), _S),

    ("replace", (_S, _S), _S),
    ("pad_left", (_COUNT, _S), _S),
    ("pad_right", (_COUNT, _S), _S),

    ("to_i32", (), _maybe(_I32)),
    ("to_i64", (), _maybe(_I64)),
    ("to_f64", (), _maybe(BuiltinType.F64)),
)}

# The inline rows: no generated function. SLIR lowers `get` and the four producers of an
# iterator over the text (`TEXT_ITERATORS`); the back end emits the rest. `get` has a row in
# both tables: `get(i)` here, `get(a, b)` in `METHOD_SPECS`. A lookup takes the name and the
# argument count.
INLINE_SPECS = {row[0]: _spec(*row) for row in (
    ("is_empty", (), _BOOL),
    ("clone", (), _S),
    ("as_bytes", (), DynamicArrayType(BuiltinType.U8)),
    (STRING_BYTE_VIEW_METHOD, (_I64, _I64), _S),
    ("get", (_IDX,), _maybe(BuiltinType.CHAR)),
    ("chars", (), IteratorType(element_type=BuiltinType.CHAR)),
    ("split", (_S,), lent_iterator(_S)),
    ("lines", (), lent_iterator(_S)),
    ("split_whitespace", (), lent_iterator(_S)),
)}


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
    """Check if a method name is a built-in string method."""
    return bool(_rows_of(method_name))


def generate_module_ir() -> ir.Module:
    """Generate complete strings module as LLVM IR module."""
    from sushi_lang.sushi_stdlib.src.ir_common import create_stdlib_module
    module = create_stdlib_module("collections.strings")

    emit_utf8_count_intrinsic(module)
    emit_utf8_char_range_intrinsic(module)

    emit_string_size(module)
    emit_string_len(module)
    emit_string_is_ascii(module)
    # Note: is_empty is NOT included - it's an inline intrinsic in compiler/is_empty.py
    emit_string_concat(module)
    emit_string_append(module)

    emit_string_to_bytes(module)
    emit_string_join(module)

    emit_string_upper(module)
    emit_string_lower(module)
    emit_string_cap(module)

    emit_string_starts_with(module)
    emit_string_ends_with(module)
    emit_string_contains(module)
    emit_string_find(module)
    emit_string_find_last(module)
    emit_string_count(module)
    emit_string_split_once(module)
    emit_string_rsplit_once(module)

    emit_string_trim(module)
    emit_string_tleft(module)
    emit_string_tright(module)

    emit_string_get(module)
    emit_string_sleft(module)
    emit_string_sright(module)

    emit_string_replace(module)
    emit_string_reverse(module)
    emit_string_repeat(module)
    emit_string_pad_left(module)
    emit_string_pad_right(module)
    emit_string_strip_prefix(module)
    emit_string_strip_suffix(module)

    emit_string_to_i32(module)
    emit_string_to_i64(module)
    emit_string_to_f64(module)

    return module


def generate_strings_module() -> str:
    """Generate complete strings module as LLVM IR string."""
    return str(generate_module_ir())


def compile_to_bitcode(output_path: str = "stdlib/dist/collections/strings.bc"):
    """Compile the strings module to LLVM bitcode."""
    ir_code = generate_strings_module()

    llvm_module = llvm.parse_assembly(ir_code)
    llvm_module.verify()

    with open(output_path, "wb") as f:
        f.write(llvm_module.as_bitcode())

    print(f"Compiled strings module to {output_path}")


if __name__ == "__main__":
    ir_code = generate_strings_module()
    print(ir_code)
    print("\n" + "=" * 80 + "\n")

    compile_to_bitcode()
