"""Recognition, arity and return types of the built-in primitive methods."""
from __future__ import annotations

from sushi_lang.semantics.typesys import BuiltinType, Type


_ALL_PRIMITIVES = frozenset({
    BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64,
    BuiltinType.U8, BuiltinType.U16, BuiltinType.U32, BuiltinType.U64,
    BuiltinType.F32, BuiltinType.F64, BuiltinType.BOOL, BuiltinType.CHAR, BuiltinType.STRING,
})

# The primitives whose clone() this module owns. `string` is absent, and the split from
# the string method table STAYS: a string clone deep-copies a heap buffer while every
# other primitive's clone is the identity, so one name would cover two mechanisms. A
# STRING row here would also be unreachable, because the typecheck pass consults the string table
# first. The rule is one SEAM, not one table -- `builtin_method_exists` ORs both families,
# and tests/unit/test_clone_totality.py asks only through it.
_CLONE_PRIMITIVES = _ALL_PRIMITIVES - {BuiltinType.STRING}

# The bit methods are on the unsigned integers alone (STDFIRST D7): a signed value goes
# through its unsigned twin, `(x as u32).leading_zeros()`.
_UNSIGNED = (BuiltinType.U8, BuiltinType.U16, BuiltinType.U32, BuiltinType.U64)
_SIGNED = (BuiltinType.I8, BuiltinType.I16, BuiltinType.I32, BuiltinType.I64)
_INTEGERS = _SIGNED + _UNSIGNED

#: The wrapping methods whose answer is one LLVM add, sub or mul with no flag, in each
#: overflow mode. The call site emits the instruction, so no call crosses a unit.
#: `wrapping_neg` takes no argument; the others take one of the receiver type.
WRAPPING_BINARY_METHODS = ("wrapping_add", "wrapping_sub", "wrapping_mul")
WRAPPING_METHODS = WRAPPING_BINARY_METHODS + ("wrapping_neg",)

#: The order methods of the numbers: one `llvm.smin`, `umin`, `minnum` (and the `max`
#: twins) at the call. A float NaN on one side gives the other value.
MINMAX_METHODS = ("min", "max")
_NUMBERS = _INTEGERS + (BuiltinType.F32, BuiltinType.F64)

#: The saturating methods of the integers: one `llvm.*.sat` intrinsic at the call, the same
#: answer in each overflow mode.
SATURATING_METHODS = ("saturating_add", "saturating_sub", "saturating_mul")

#: The saturating methods of the signed integers that take no argument: `0 - x` through
#: `llvm.ssub.sat`, so the smallest value gives the largest value. An unsigned type has
#: none (the Rust rule).
SATURATING_SIGNED_METHODS = ("saturating_neg", "saturating_abs")

#: The checked methods of the integers: one `llvm.*.with.overflow` intrinsic at the call.
#: A result out of the range of the type gives `Maybe.None()`, in each overflow mode.
CHECKED_BINARY_METHODS = ("checked_add", "checked_sub", "checked_mul")
CHECKED_METHODS = CHECKED_BINARY_METHODS + ("checked_neg",)

#: The rotate methods of the integers: one funnel shift (`llvm.fshl`, `llvm.fshr`) at the
#: call, with the value as both operands. The count is a `u32`, taken modulo the width.
ROTATE_METHODS = ("rotate_left", "rotate_right")

#: The floor division methods of the integers: the quotient rounds toward negative infinity,
#: and the remainder has the sign of the divisor. A divisor of 0, and the smallest signed
#: value over -1, follow the rule of `/` and `%` (`slir/lower_division.py`).
FLOOR_DIVISION_METHODS = ("div_floor", "rem_floor")

#: `abs` of the signed integers and the floats: `0 - x` for a negative integer, through the
#: overflow rule of the unary minus, and one `llvm.fabs` for a float.
_SIGNED_NUMBERS = _SIGNED + (BuiltinType.F32, BuiltinType.F64)

#: The ASCII class tests of `u8`. Each one reads the byte value alone: a byte from 128 to
#: 255 is in no class.
ASCII_BYTE_CLASSES = ("is_ascii_digit", "is_ascii_upper", "is_ascii_lower", "is_ascii_alnum",
                      "is_ascii_hex", "is_ascii_space")

#: The methods whose call answers `Maybe@(R)`, where R is the type of the row.
PRIMITIVE_METHOD_MAYBE = frozenset(CHECKED_METHODS + ("hex_value",))

# method name -> {receiver type: return type}. Keyed per (method, RECEIVER) because
# to_bits() is receiver-dependent -- f32 yields u32, f64 yields u64 -- and the width is
# the whole point. Sole authority for both questions; PRIMITIVE_METHOD_TYPES is a derived
# view, so the two cannot drift.
PRIMITIVE_METHOD_RETURNS: dict[str, dict[BuiltinType, BuiltinType]] = {
    "to_str": dict.fromkeys(sorted(_ALL_PRIMITIVES, key=str), BuiltinType.STRING),
    "hash": dict.fromkeys(sorted(_ALL_PRIMITIVES, key=str), BuiltinType.U64),
    "to_bits": {BuiltinType.F32: BuiltinType.U32, BuiltinType.F64: BuiltinType.U64},
    # The identity: a primitive owns no heap. It must still EXIST, because one
    # monomorphized body has to satisfy `T = i32` and `T = string` alike.
    "clone": {t: t for t in sorted(_CLONE_PRIMITIVES, key=str)},
    "reverse_bits": {t: t for t in _UNSIGNED},
    "leading_zeros": dict.fromkeys(_UNSIGNED, BuiltinType.I32),
    "trailing_zeros": dict.fromkeys(_UNSIGNED, BuiltinType.I32),
    **{name: {t: t for t in _INTEGERS} for name in WRAPPING_METHODS},
    **{name: {t: t for t in _NUMBERS} for name in MINMAX_METHODS},
    "clamp": {t: t for t in _NUMBERS},
    "swap_bytes": {t: t for t in _INTEGERS},
    **{name: {t: t for t in _INTEGERS} for name in SATURATING_METHODS},
    **{name: {t: t for t in _SIGNED} for name in SATURATING_SIGNED_METHODS},
    **{name: {t: t for t in _INTEGERS} for name in CHECKED_METHODS},
    **{name: {t: t for t in _INTEGERS} for name in ROTATE_METHODS},
    **{name: {t: t for t in _INTEGERS} for name in FLOOR_DIVISION_METHODS},
    "abs": {t: t for t in _SIGNED_NUMBERS},
    # The methods of `char` (docs/language-reference.md, the char section).
    "is_ascii": {BuiltinType.CHAR: BuiltinType.BOOL},
    "is_whitespace": {BuiltinType.CHAR: BuiltinType.BOOL},
    "is_digit": {BuiltinType.CHAR: BuiltinType.BOOL},
    "utf8_len": {BuiltinType.CHAR: BuiltinType.I64},
    # The ASCII methods of `u8` and `char` (docs/stdlib/text/ascii.md).
    **{name: {BuiltinType.U8: BuiltinType.BOOL} for name in ASCII_BYTE_CLASSES},
    "is_ascii_alpha": dict.fromkeys((BuiltinType.CHAR, BuiltinType.U8), BuiltinType.BOOL),
    "to_ascii_lower": {BuiltinType.CHAR: BuiltinType.CHAR, BuiltinType.U8: BuiltinType.U8},
    "to_ascii_upper": {BuiltinType.CHAR: BuiltinType.CHAR, BuiltinType.U8: BuiltinType.U8},
    "hex_value": {BuiltinType.U8: BuiltinType.U8},
}

#: A parameter whose type is the type of the receiver.
SELF_PARAM = "Self"

#: The parameter types of a primitive method that takes an argument; every other method
#: takes none. `SELF_PARAM` stands for the type of the receiver.
PRIMITIVE_METHOD_PARAMS: dict[str, tuple[BuiltinType | str, ...]] = {
    "is_digit": (BuiltinType.I32,),
    **{name: (SELF_PARAM,) for name in WRAPPING_BINARY_METHODS},
    **{name: (SELF_PARAM,) for name in MINMAX_METHODS},
    "clamp": (SELF_PARAM, SELF_PARAM),
    **{name: (SELF_PARAM,) for name in SATURATING_METHODS},
    **{name: (SELF_PARAM,) for name in CHECKED_BINARY_METHODS},
    **{name: (BuiltinType.U32,) for name in ROTATE_METHODS},
    **{name: (SELF_PARAM,) for name in FLOOR_DIVISION_METHODS},
}

# Method name -> the primitive types that carry it. Derived; do not edit independently.
PRIMITIVE_METHOD_TYPES: dict[str, frozenset] = {
    name: frozenset(returns) for name, returns in PRIMITIVE_METHOD_RETURNS.items()
}


#: The argument count of each primitive method.
PRIMITIVE_METHOD_ARITY: dict[str, int] = {
    name: len(PRIMITIVE_METHOD_PARAMS.get(name, ())) for name in PRIMITIVE_METHOD_RETURNS}


def has_primitive_method(target_type: Type, method_name: str) -> bool:
    """Check if a primitive type carries the named builtin method."""
    carriers = PRIMITIVE_METHOD_TYPES.get(method_name)
    return carriers is not None and target_type in carriers


def primitive_method_return_type(target_type: Type, method_name: str) -> Type | None:
    """Return type of a builtin primitive method call, or None if this pair has none. For a
    name in `PRIMITIVE_METHOD_MAYBE` it is the payload type of the `Maybe` that the call
    answers."""
    return PRIMITIVE_METHOD_RETURNS.get(method_name, {}).get(target_type)


def primitive_method_params(target_type: Type, method_name: str) -> tuple[Type, ...]:
    """The parameter types of a primitive method on `target_type`."""
    return tuple(target_type if param == SELF_PARAM else param
                 for param in PRIMITIVE_METHOD_PARAMS.get(method_name, ()))
