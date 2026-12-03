"""LLVM utility functions for casting, helpers, and general-purpose operations."""
from __future__ import annotations
from typing import TYPE_CHECKING

from llvmlite import ir
from sushi_lang.internals.errors import raise_internal_error

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


class LLVMUtils:
    """Utility class providing casting and helper operations for LLVM code generation."""

    def __init__(self, codegen: 'LLVMCodegen') -> None:
        """Initialize utility class with reference to main codegen instance."""
        self.codegen = codegen

    def as_i1(self, v: ir.Value) -> ir.Value:
        """Convert value to i1 (boolean) for conditional expressions."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        ty = v.type

        if isinstance(ty, ir.IntType) and ty.width == 1:
            return v

        if isinstance(ty, ir.IntType):
            return self.codegen.builder.icmp_unsigned('!=', v, ir.Constant(ty, 0))

        if isinstance(ty, ir.PointerType):
            return self.codegen.builder.icmp_unsigned('!=', v, ir.Constant(ty, None))

        # An enum has no truth value. Reading the Ok tag here WAS the truthiness of a
        # Result, and it is gone with #522: a condition is a bool, the typecheck pass
        # refuses every wrapper with CE2516, and nothing reaches this point holding an
        # enum. A shape that does is a hole in that refusal, so it reports rather than
        # answers.
        raise_internal_error("CE0017", src=str(ty), dst="i1")

    def bool_answer(self, v: ir.Value, to_i1: bool) -> ir.Value:
        """A built-in method's `bool`, in the shape its caller asked for (#737).

        A `bool` is an `i8` everywhere in the language, and a CONDITION is an `i1`.
        Every built-in bool method builds its answer out of a comparison, so one of
        the two conversions always applies and the caller's `to_i1` says which. Four
        dispatchers answered this by hand, and two of them handed back the comparison
        in both positions -- an `i1` in a `bool` return, which fails the verifier.
        """
        return self.as_i1(v) if to_i1 else self.as_i8(v)

    def as_i8(self, v: ir.Value) -> ir.Value:
        """Convert integer value to i8 with appropriate width conversion."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        if isinstance(v.type, ir.IntType):
            if v.type.width == 8:
                return v
            if v.type.width == 1:
                return self.codegen.builder.zext(v, self.codegen.i8)
            if v.type.width in (32, 64):
                return self.codegen.builder.trunc(v, self.codegen.i8)
        raise_internal_error("CE0017", src=str(v.type), dst="i8")

    def convert_int_to_i32(self, v: ir.Value, is_signed: bool = True) -> ir.Value:
        """Convert any integer type to i32 with proper signed/unsigned handling."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        ty = v.type

        if not isinstance(ty, ir.IntType):
            raise_internal_error("CE0017", src=str(ty), dst="i32")

        if ty.width == 32:
            return v
        elif ty.width < 32:
            if is_signed:
                return self.codegen.builder.sext(v, self.codegen.i32)
            else:
                return self.codegen.builder.zext(v, self.codegen.i32)
        else:
            return self.codegen.builder.trunc(v, self.codegen.i32)

    def as_i32(self, v: ir.Value) -> ir.Value:
        """Convert integer or float value to i32 with appropriate conversion."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        ty = v.type
        if isinstance(ty, ir.IntType):
            return self.convert_int_to_i32(v, is_signed=False)
        elif isinstance(ty, (ir.FloatType, ir.DoubleType)):
            return self.codegen.builder.fptosi(v, self.codegen.i32)
        raise_internal_error("CE0017", src=str(ty), dst="i32")

    def require_index(self, v: ir.Value) -> ir.Value:
        """The value of an index position: SLIR widened it to i64 (docs/adr/0001).

        Nothing is widened here, because the sign of the source type is gone. Any other
        width is an internal error.
        """
        if v.type != ir.IntType(64):
            raise_internal_error("CE0017", src=str(v.type), dst="i64")
        return v

    def index_as_i32(self, v: ir.Value) -> ir.Value:
        """The i64 value of an index position, saturated to the i32 range, for a string
        function that still takes its index as an i32. A truncation is not sound: 2^32
        would read as 0. An index above the i32 maximum into a string of more characters
        reads at the i32 maximum: a known limit (docs/agents/known-limitations.md)."""
        return self._narrow(self.require_index(v), trap_above=False)

    def count_as_i32(self, v: ir.Value) -> ir.Value:
        """The i64 value of a string count position as the i32 that `repeat`, `pad_left` and
        `pad_right` still take: a count above the i32 maximum stops the program with RE2033,
        and a count below the i32 minimum saturates, so it stays negative and counts as
        zero. The functions count in i64 inside."""
        return self._narrow(self.require_index(v), trap_above=True)

    def precision_as_i32(self, v: ir.Value) -> ir.Value:
        """The i64 byte count of a `%.*s` operand as the C `int` that printf takes: a count
        above the i32 maximum saturates, so the precision is never wrapped or negative.
        Only a trap text reads it, and the program stops after it."""
        return self._narrow(self.require_index(v), trap_above=False)

    def count_as_length(self, v: ir.Value) -> ir.Value:
        """The i64 value of a count position as the i64 of a length. SLIR saturated a `u64`
        count above the i64 maximum to that maximum, so the maximum stops the program with
        RE2033: no length holds it. A negative count stays negative and counts as zero."""
        wide = self.require_index(v)
        ceiling = (1 << 63) - 1
        if isinstance(wide, ir.Constant) and isinstance(wide.constant, int) \
                and wide.constant != ceiling:
            return wide
        builder = self.codegen.builder
        if builder is None:
            raise_internal_error("CE0009")
        too_large = builder.icmp_signed("==", wide, ir.Constant(wide.type, ceiling),
                                        name="count_too_large")
        with builder.if_then(too_large, likely=False):
            self.codegen.runtime.errors.emit_runtime_error_with_values("RE2033", wide)
            builder.unreachable()
        return wide

    def _narrow(self, wide: ir.Value, *, trap_above: bool) -> ir.Value:
        """The one narrowing of an i64 index position to an i32 that no check proved."""
        builder = self.codegen.builder
        if builder is None:
            raise_internal_error("CE0009")
        i64, i32 = wide.type, self.codegen.i32
        floor, ceiling = -(1 << 31), (1 << 31) - 1
        if isinstance(wide, ir.Constant) and isinstance(wide.constant, int):
            value = (wide.constant + (1 << 63)) % (1 << 64) - (1 << 63)
            if value <= ceiling or not trap_above:
                return ir.Constant(i32, min(max(value, floor), ceiling))
        low, high = ir.Constant(i64, floor), ir.Constant(i64, ceiling)
        if trap_above:
            too_large = builder.icmp_signed(">", wide, high, name="count_too_large")
            fail = builder.append_basic_block(name="count_too_large")
            ok = builder.append_basic_block(name="count_fits")
            builder.cbranch(too_large, fail, ok)
            builder.position_at_end(fail)
            self.codegen.runtime.errors.emit_runtime_error_with_values("RE2033", wide)
            builder.unreachable()
            builder.position_at_end(ok)
        else:
            wide = builder.select(builder.icmp_signed(">", wide, high), high, wide,
                                  name="index_ceiling")
        wide = builder.select(builder.icmp_signed("<", wide, low), low, wide,
                              name="index_floor")
        return builder.trunc(wide, i32, name="index_i32")

    def cast_to_int_width(self, v: ir.Value, dst: ir.IntType) -> ir.Value:
        """Cast value to target integer width using dispatch table."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")

        width_dispatch = {
            32: lambda: self.as_i32(v),
            8: lambda: self.as_i8(v),
        }

        if dst.width in width_dispatch:
            return width_dispatch[dst.width]()

        if isinstance(v.type, ir.IntType):
            if v.type.width < dst.width:
                return self.codegen.builder.zext(v, dst)
            elif v.type.width > dst.width:
                return self.codegen.builder.trunc(v, dst)
            else:
                return v

        raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

    def cast_for_param(self, v: ir.Value, dst: ir.Type) -> ir.Value:
        """Cast expression value to match function parameter type."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        if v.type == dst:
            return v

        if isinstance(dst, ir.IntType):
            return self._cast_to_int_width(v, dst)

        if isinstance(dst, (ir.FloatType, ir.DoubleType)):
            return self._cast_to_float(v, dst)

        if isinstance(dst, ir.PointerType):
            return self._cast_to_pointer(v, dst)

        if isinstance(dst, ir.ArrayType):
            return self._cast_to_array(v, dst)

        # A value read off a POINTER receiver arrives as its ADDRESS: `self.field` inside a
        # `poke self` method is a GEP and not a load. A dynamic array is the case that
        # shows it, because the rule is that a `T[]` is its descriptor BY VALUE everywhere
        # (docs/design/array-representation.md), so a parameter wanting the descriptor got
        # the address and answered CE0017 -- an INTERNAL code for an ordinary program. The
        # pointee must match the destination EXACTLY, so this can only ever load what the
        # parameter already asked for. Reached, and kept on that evidence (#553): a
        # `poke self` method's array field handed to a parameter
        # (`tests/perks/method_arguments/`), and the buffered handles
        # (`tests/stdlib/io/buffered/`, `tests/stdlib/io/contracts/buffered/`).
        if isinstance(v.type, ir.PointerType) and v.type.pointee == dst:
            return self.codegen.builder.load(v, name="param_by_value")

        # Struct type checks (exact match required - no conversion between different struct
        # types). BaseStructType so a user struct's identified type (#257) reports the
        # specific "cannot convert struct to struct" diagnostic rather than the generic one.
        if isinstance(dst, ir.types.BaseStructType) and isinstance(v.type, ir.types.BaseStructType):
            raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

        raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

    def _cast_to_int_width(self, v: ir.Value, dst: ir.IntType) -> ir.Value:
        """Cast value to target integer width using dispatch table."""
        return self.cast_to_int_width(v, dst)

    def _cast_to_float(self, v: ir.Value, dst: ir.Type) -> ir.Value:
        """Cast value to target float type."""
        if isinstance(v.type, ir.IntType):
            return self.codegen.builder.sitofp(v, dst)
        elif isinstance(v.type, (ir.FloatType, ir.DoubleType)):
            if isinstance(dst, ir.DoubleType) and isinstance(v.type, ir.FloatType):
                return self.codegen.builder.fpext(v, dst)
            elif isinstance(dst, ir.FloatType) and isinstance(v.type, ir.DoubleType):
                return self.codegen.builder.fptrunc(v, dst)
        raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

    def _cast_to_pointer(self, v: ir.Value, dst: ir.PointerType) -> ir.Value:
        """Cast value to pointer type (mainly for string pointers)."""
        if isinstance(dst.pointee, ir.IntType) and dst.pointee.width == 8:
            if isinstance(v.type, ir.PointerType) and isinstance(v.type.pointee, ir.IntType) and v.type.pointee.width == 8:
                return v
        raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

    def _cast_to_array(self, v: ir.Value, dst: ir.ArrayType) -> ir.Value:
        """Cast value to array type (requires exact match)."""
        if isinstance(v.type, ir.ArrayType):
            if v.type.element == dst.element and v.type.count == dst.count:
                return v
        raise_internal_error("CE0017", src=str(v.type), dst=str(dst))

    def cstr_ptr(self, gv: ir.GlobalVariable) -> ir.Value:
        """Get pointer to first character of a global C-string constant."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        zero32 = ir.Constant(self.codegen.i32, 0)
        return self.codegen.builder.gep(gv, [zero32, zero32], inbounds=True)
