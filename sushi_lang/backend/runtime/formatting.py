"""Formatting operations for LLVM code generation."""
from __future__ import annotations

import typing

from llvmlite import ir
from sushi_lang.backend.string_chars import emit_char_utf8
from sushi_lang.backend.string_layout import string_size_i64
from sushi_lang.semantics.typesys import BuiltinType

from sushi_lang.backend.constants.llvm_values import make_i64_const
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.runtime.constants import FORMAT_STRINGS, STDOUT_FD
from sushi_lang.backend.string_constants import text_global
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.memory.allocas import entry_alloca

if typing.TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


_WRITE_ALL = "__sushi_write_all"
_WRITE_PART = 1 << 30


class FormattingOperations:
    """Manages formatting operations and type conversions."""

    def __init__(self, codegen: LLVMCodegen) -> None:
        """Initialize with reference to main codegen instance."""
        self.codegen = codegen
        self._format_strings: dict[str, ir.GlobalVariable] = {}

    def declare_format_strings(self) -> None:
        """Declare the format strings every module uses, in one fixed order."""
        for name in ("i32", "str", "f32", "f64"):
            self._format_global(name)

    def emit_console_write(self, data_ptr: ir.Value, length: ir.Value,
                           fd: int = STDOUT_FD, builder: ir.IRBuilder | None = None) -> None:
        """The ONE route from a print statement to a descriptor.

        `print`, `println` and every value kind between them reach the console here and
        nowhere else. The route used to be libc stdio, which BUFFERS: when the stream is
        a pipe rather than a terminal, stdio holds every byte until exit, while a
        descriptor write reaches the kernel at once. The two orders then disagree, and
        the captured output is not the written one (HANDLES.md, Phase 5).

        `length` is a byte count of any integer width; it is widened here so that no
        caller has to remember which width `write(2)` takes. `builder` names the builder
        to emit into, for a generated method body that has one of its own. The bytes go
        out in parts (`_write_all`), so a count above the i32 maximum is written whole.
        """
        builder = builder if builder is not None else self.codegen.builder
        # A byte count is never negative, so the widening is a zext at every width.
        count = length if length.type == self.codegen.types.i64 \
            else builder.zext(length, self.codegen.types.i64, name="write_count")
        builder.call(self._write_all(), [ir.Constant(self.codegen.i32, fd), data_ptr, count])

    def _write_all(self) -> ir.Function:
        """`void __sushi_write_all(i32 fd, i8* data, i64 count)`: `write(2)` in parts of at
        most `_WRITE_PART` bytes until `count` bytes are out. macOS refuses a count above
        the i32 maximum, and Linux writes at most 0x7ffff000 bytes in one call. A part that
        writes nothing, or fails, ends the loop: a print has no error channel."""
        module = self.codegen.module
        existing = module.globals.get(_WRITE_ALL)
        if isinstance(existing, ir.Function):
            return existing
        i64 = self.codegen.types.i64
        i8_ptr = self.codegen.i8.as_pointer()
        fn = ir.Function(module, ir.FunctionType(ir.VoidType(), [self.codegen.i32, i8_ptr, i64]),
                         name=_WRITE_ALL)
        fn.linkage = "internal"
        fd, data, count = fn.args
        entry = fn.append_basic_block("entry")
        head = fn.append_basic_block("head")
        body = fn.append_basic_block("body")
        advance = fn.append_basic_block("advance")
        done = fn.append_basic_block("done")
        b = ir.IRBuilder(entry)
        b.branch(head)

        b.position_at_end(head)
        at = b.phi(i8_ptr, name="at")
        left = b.phi(i64, name="left")
        at.add_incoming(data, entry)
        left.add_incoming(count, entry)
        b.cbranch(b.icmp_signed(">", left, ir.Constant(i64, 0)), body, done)

        b.position_at_end(body)
        part_max = ir.Constant(i64, _WRITE_PART)
        part = b.select(b.icmp_unsigned(">", left, part_max), part_max, left, name="part")
        written = b.call(self.codegen.runtime.libc_stdio.fd_write, [fd, at, part],
                         name="written")
        b.cbranch(b.icmp_signed(">", written, ir.Constant(written.type, 0)), advance, done)

        b.position_at_end(advance)
        at.add_incoming(b.gep(at, [written], name="next_at"), advance)
        left.add_incoming(b.sub(left, written, name="next_left"), advance)
        b.branch(head)

        b.position_at_end(done)
        b.ret_void()
        return fn

    def _emit_formatted_write(self, fmt_ptr: ir.Value, value: ir.Value,
                              is_line: bool, size: int = 64) -> None:
        """Format one scalar into a frame buffer and write it, newline included.

        `sprintf` answers the byte count, so the newline is appended to the buffer
        rather than written separately -- one call to the kernel for the whole line.
        The buffer is an ENTRY alloca, so a print inside a loop does not grow the frame.
        """
        builder = self.codegen.builder
        i8 = self.codegen.i8
        slot = entry_alloca(self.codegen.builder, ir.ArrayType(i8, size + 1), "print_buf")
        buf = builder.bitcast(slot, i8.as_pointer(), name="print_buf_ptr")
        written = builder.call(self.codegen.runtime.libc_strings.sprintf,
                               [buf, fmt_ptr, value], name="print_len")
        if is_line:
            end = builder.gep(buf, [written], name="print_end")
            builder.store(ir.Constant(i8, ord("\n")), end)
            written = builder.add(written, ir.Constant(self.codegen.i32, 1))
        self.emit_console_write(buf, written)

    def emit_print_value(self, v: ir.Value, is_line: bool = False,
                         semantic_type=None) -> None:
        """Write one value to the console, with the newline when `is_line` asks."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        if self.codegen.runtime.libc_strings.sprintf is None:
            raise_internal_error("CE0013", name="sprintf")

        if self.codegen.types.is_string_type(v.type):
            # The fat pointer carries its own byte count, so the string is written in
            # place: no format pass, and no heap C-string copy (#141). A string of any
            # length goes out whole, which a frame buffer could not promise.
            data_ptr = self.codegen.builder.extract_value(v, 0)
            size = string_size_i64(self.codegen.builder, v)
            self.emit_console_write(data_ptr, size)
            if is_line:
                self._emit_newline()
            return

        if semantic_type == BuiltinType.CHAR:
            data_ptr, size = emit_char_utf8(self.codegen, v)
            self.emit_console_write(data_ptr, size)
            if is_line:
                self._emit_newline()
            return

        if isinstance(v.type, ir.FloatType):
            fmt_ptr = self.codegen.utils.cstr_ptr(self._format_global("f32"))
            f64_val = self.codegen.builder.fpext(v, self.codegen.types.f64)
            self._emit_formatted_write(fmt_ptr, f64_val, is_line)
            return

        if isinstance(v.type, ir.DoubleType):
            fmt_ptr = self.codegen.utils.cstr_ptr(self._format_global("f64"))
            self._emit_formatted_write(fmt_ptr, v, is_line)
            return

        self._emit_print_integer(v, semantic_type, is_line)

    def _emit_newline(self) -> None:
        """Write the one byte a `println` adds after a string."""
        newline = self._get_format_string("newline")
        self.emit_console_write(newline, ir.Constant(self.codegen.i32, 1))

    def _emit_print_integer(self, v: ir.Value, semantic_type=None,
                            is_line: bool = False) -> None:
        """Print an integer at its own width with signedness-aware formatting."""
        from sushi_lang.semantics.type_predicates import is_unsigned_int

        builder = self.codegen.builder

        width = v.type.width if isinstance(v.type, ir.IntType) else 32
        is_bool = (width == 1 or semantic_type == BuiltinType.BOOL)
        is_signed = not is_unsigned_int(semantic_type)

        if is_bool:
            self._emit_print_bool(v, is_line)
            return

        if not isinstance(v.type, ir.IntType):
            fmt_ptr = self._get_format_string("i32")
            self._emit_formatted_write(fmt_ptr, self.codegen.utils.as_i32(v), is_line)
            return

        if width < 32:
            value = builder.sext(v, self.codegen.i32) if is_signed \
                else builder.zext(v, self.codegen.i32)
            name = "i32" if is_signed else "u32"
        elif width == 32:
            value = v
            name = "i32" if is_signed else "u32"
        else:
            value = v
            name = "i64" if is_signed else "u64"

        fmt_ptr = self._get_format_string(name)
        self._emit_formatted_write(fmt_ptr, value, is_line)

    def _emit_print_bool(self, v: ir.Value, is_line: bool = False) -> None:
        """Print a bool as the word it is: true or false, never 1 or 0 (#523).

        #516 moved the interpolation hole to the words and left the print statements
        on %d, so `println(flag)` and `println("{flag}")` disagreed about one value.
        Both spellings go through emit_bool_to_string now.
        """
        self.emit_print_value(self.emit_bool_to_string(v), is_line=is_line)

    def emit_integer_to_string(self, int_value: ir.Value, is_signed: bool, bit_width: int) -> ir.Value:
        """Generate integer to string conversion using sprintf."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        if self.codegen.runtime.libc_strings.sprintf is None:
            raise_internal_error("CE0013", name="sprintf")
        if bit_width <= 32:
            if is_signed:
                fmt_str = self._get_format_string("i32")
            else:
                fmt_str = self._get_format_string("u32")
        else:  # 64-bit
            if is_signed:
                fmt_str = self._get_format_string("i64")
            else:
                fmt_str = self._get_format_string("u64")

        buffer = self._allocate_conversion_buffer(32)

        converted_value = self._prepare_integer_for_sprintf(int_value, is_signed, bit_width)

        self.codegen.builder.call(self.codegen.runtime.libc_strings.sprintf, [buffer, fmt_str, converted_value])

        return self.codegen.runtime.strings.emit_cstr_to_fat_pointer(buffer, owned=1, ascii=True)

    def emit_float_to_string(self, float_value: ir.Value, is_double: bool) -> ir.Value:
        """Generate float to string conversion using sprintf."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")
        if self.codegen.runtime.libc_strings.sprintf is None:
            raise_internal_error("CE0013", name="sprintf")
        if is_double:
            fmt_str = self._get_format_string("f64")
        else:
            fmt_str = self._get_format_string("f32")
            float_value = self.codegen.builder.fpext(float_value, self.codegen.types.f64)

        buffer = self._allocate_conversion_buffer(64)

        self.codegen.builder.call(self.codegen.runtime.libc_strings.sprintf, [buffer, fmt_str, float_value])

        return self.codegen.runtime.strings.emit_cstr_to_fat_pointer(buffer, owned=1, ascii=True)

    def emit_bool_to_string(self, bool_value: ir.Value) -> ir.Value:
        """Generate bool to string conversion."""
        if self.codegen.builder is None:
            raise_internal_error("CE0009")

        true_str = self.codegen.runtime.strings.emit_string_literal(FORMAT_STRINGS["bool_true"])
        false_str = self.codegen.runtime.strings.emit_string_literal(FORMAT_STRINGS["bool_false"])

        if bool_value.type != self.codegen.i1:
            bool_value = self.codegen.utils.as_i1(bool_value)

        return self.codegen.builder.select(bool_value, true_str, false_str)

    def _format_global(self, name: str) -> ir.GlobalVariable:
        """The global that holds the `FORMAT_STRINGS` text of `name`, made on first use."""
        existing = self._format_strings.get(name)
        if existing is None:
            existing = text_global(self.codegen.module, f".fmt.{name}", FORMAT_STRINGS[name])
            self._format_strings[name] = existing
        return existing

    def _get_format_string(self, name: str) -> ir.Value:
        """A pointer to the first byte of the format string of `name`."""
        zero = ir.Constant(self.codegen.i32, 0)
        return self.codegen.builder.gep(self._format_global(name), [zero, zero])

    def _allocate_conversion_buffer(self, size: int) -> ir.Value:
        """Allocate a buffer for type-to-string conversion.

        The buffer is the data of an ordinary owned string. The position of that string
        gives it its one owner, so no print frame claims the buffer here.
        """
        buffer_size = make_i64_const(size)
        return emit_malloc(self.codegen, self.codegen.builder, buffer_size)

    def _prepare_integer_for_sprintf(
        self, int_value: ir.Value, is_signed: bool, bit_width: int
    ) -> ir.Value:
        """Prepare integer value for sprintf by converting to appropriate type."""
        if bit_width < 32:
            if is_signed:
                return self.codegen.builder.sext(int_value, self.codegen.i32)
            else:
                return self.codegen.builder.zext(int_value, self.codegen.i32)
        else:
            return int_value
