"""Main function wrapper handling for C compatibility."""
from __future__ import annotations
from typing import TYPE_CHECKING, Optional

from llvmlite import ir
from sushi_lang.semantics.externs_manifest import (
    SAVED_ARGC_SYMBOL, SAVED_ARGV_SYMBOL, USER_MAIN_SYMBOL,
)
from sushi_lang.semantics.typesys import BuiltinType, DynamicArrayType, Type as Ty
from sushi_lang.backend import enum_utils
from sushi_lang.backend.destructors import emit_value_destructor
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.internals.errors import raise_internal_error
from sushi_lang.backend.runtime.constants import IONBF

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


class MainFunctionWrapper:
    """Handles main function wrapping for C interoperability."""

    def __init__(self, codegen: 'LLVMCodegen') -> None:
        """Initialize wrapper with reference to main codegen instance."""
        self.codegen = codegen

    def extract_value_from_result_enum(
        self,
        result_enum: ir.Value,
        value_type: ir.Type,
        semantic_type: Ty
    ) -> tuple[ir.Value, ir.Value]:
        """Extract the Ok value from a Result<T> enum."""
        is_ok = enum_utils.check_enum_variant(
            self.codegen, result_enum, variant_index=0, signed=True, name="is_ok"
        )

        # Read the payload back through a typed pointer INTO the byte buffer. Do NOT memcpy
        # the [N x i8] blob into a value-typed alloca and load that: the round trip
        # miscompiled the trailing field of a payload holding nested string fat pointers at
        # -O1/-O2 (#119). One typed load is both robust and cheaper.
        # The slot is scratch: the payload is loaded straight back out, so one slot per
        # site is enough. Where it goes is `backend/memory/allocas.py`'s to say (#589).
        data_array = enum_utils.extract_enum_data(self.codegen, result_enum, name="result_data")
        data_alloca = entry_alloca(self.codegen.builder, data_array.type, "result_data_slot")
        self.codegen.builder.store(data_array, data_alloca)

        value_ptr = self.codegen.builder.bitcast(data_alloca, value_type.as_pointer())
        # Natural alignment: the payload slot is a [K x i64] array (#300 phase 2), so
        # the alloca is 8-aligned and the packed-layout `align=1` (#145) is gone.
        value = self.codegen.builder.load(value_ptr, name="result_value")

        return (is_ok, value)

    def _unbuffer_libc_stdio(self) -> None:
        """Take the buffer off libc stdout, so a stdio write keeps its place in line.

        Sushi's own output goes to the descriptor and never through stdio (Phase 5), so
        this call is not for `print` or `println`. It is for the OTHER writer: a program
        that binds libc `printf` through an `unsafe external` block. A buffered stdio
        byte and a descriptor byte arrive in flush order rather than in call order when
        the stream is a pipe, and the program that wrote them cannot see why.

        `_IONBF` is 2 on macOS and on glibc alike, verified in both headers rather than
        remembered. A program that wants the buffer back may ask for it: this runs
        before the first user statement.
        """
        stdio = self.codegen.runtime.libc_stdio
        i32 = self.codegen.types.i32
        stream = self.codegen.builder.load(stdio.stdout_handle, name="stdio_stdout")
        self.codegen.builder.call(stdio.setvbuf, [
            stream,
            ir.Constant(self.codegen.types.i8.as_pointer(), None),
            ir.Constant(i32, IONBF),
            ir.Constant(self.codegen.types.i64, 0),
        ])

    def emit_main(self) -> ir.Function:
        """Emit the C `main` that calls the user's main and returns its exit code.

        The declaration round made both functions, and the body of the user's main is
        already defined (`user_main`). The entry block holds the stack slots alone.
        """
        c_main = self.codegen.funcs.get('main')
        user_main = self.codegen.module.globals.get(USER_MAIN_SYMBOL)
        if c_main is None or not isinstance(user_main, ir.Function):
            raise_internal_error("CE0064")

        entry = c_main.append_basic_block(name="entry")
        start = c_main.append_basic_block(name="start")
        ir.IRBuilder(entry).branch(start)
        saved = self.codegen.builder, self.codegen.func
        self.codegen.builder, self.codegen.func = ir.IRBuilder(start), c_main
        self._unbuffer_libc_stdio()

        argc, argv = c_main.args[0], c_main.args[1]
        self._save_argv(argc, argv)

        # The entrypoint pass admits `string[] args` or nothing (CE0138), so argv is the
        # one possible argument.
        args_slot = None
        user_main_args: list[ir.Value] = []
        if self.codegen.main_expects_args:
            args_slot = self.codegen._generate_argc_argv_conversion(argc, argv)
            user_main_args.append(self.codegen.builder.load(args_slot, name="args_struct"))

        self._return_exit_code(user_main, user_main_args, args_slot)

        self.codegen.builder, self.codegen.func = saved
        return c_main

    def _save_argv(self, argc: ir.Value, argv: ir.Value) -> None:
        """Keep argc and argv in the globals `SAVED_ARGC_SYMBOL` and `SAVED_ARGV_SYMBOL`.
        `args_bytes()` of `<sys/env>` reads them as C globals, for the exact bytes of each
        argument."""
        builder = self.codegen.builder
        for symbol, value in ((SAVED_ARGC_SYMBOL, argc), (SAVED_ARGV_SYMBOL, argv)):
            # `<sys/env>` declared the global already when the program reads it.
            saved = self.codegen.module.globals.get(symbol)
            if saved is None:
                saved = ir.GlobalVariable(self.codegen.module, value.type, name=symbol)
            saved.initializer = ir.Constant(saved.value_type, None)
            builder.store(value, builder.bitcast(saved, value.type.as_pointer()))

    def _return_exit_code(self, user_main: ir.Function, user_main_args: list[ir.Value],
                          args_slot: Optional[ir.Value]) -> None:
        """Call the user's main and return its value as an i32.

        The user's main is bare (CE0106 refuses a channel), so its value IS the exit
        code, widened or cut to the C `int`. The `string[]` of argv is freed after the
        call, and each element with it: each is an owned copy, repaired to valid UTF-8.
        """
        value = self.codegen.builder.call(user_main, user_main_args, name="user_main_result")

        i32 = self.codegen.types.i32
        if value.type == i32:
            converted_value = value
        elif value.type == self.codegen.types.i8:  # i8/u8 -> i32
            converted_value = self.codegen.builder.zext(value, i32, name="i8_to_int")
        elif value.type == self.codegen.types.i16:  # i16/u16 -> i32
            converted_value = self.codegen.builder.sext(value, i32, name="i16_to_int")
        elif value.type == self.codegen.types.i64:  # i64/u64 -> i32 (truncate)
            converted_value = self.codegen.builder.trunc(value, i32, name="i64_to_int")
        else:
            converted_value = ir.Constant(i32, 0)

        if args_slot is not None:
            emit_value_destructor(self.codegen, args_slot,
                                  DynamicArrayType(BuiltinType.STRING))

        self.codegen.builder.ret(converted_value)
