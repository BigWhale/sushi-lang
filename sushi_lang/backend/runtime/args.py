"""Command-line argument handling for main() wrapper generation."""
from typing import TYPE_CHECKING
import llvmlite.ir as ir
from sushi_lang.backend.string_repair import emit_utf8_repair
from sushi_lang.semantics.typesys import DynamicArrayType, BuiltinType
from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.memory.heap import emit_malloc
from sushi_lang.backend.expressions.memory import emit_byte_size_product
from sushi_lang.backend.generics.container_walk import emit_container_walk
from sushi_lang.backend import gep_utils

if TYPE_CHECKING:
    from sushi_lang.backend.codegen_llvm import LLVMCodegen


def allocate_string_array_data(codegen: 'LLVMCodegen', count: ir.Value) -> ir.Value:
    """Allocate memory for a string[] dynamic array data buffer."""
    string_struct_type = codegen.types.ll_type(BuiltinType.STRING)

    size_bytes = codegen.types.get_type_size_bytes(BuiltinType.STRING)
    alignment = codegen.types.get_type_alignment(BuiltinType.STRING)
    element_size = ((size_bytes + alignment - 1) // alignment) * alignment

    count_64 = codegen.builder.zext(count, ir.IntType(64), name="count_64")
    total_bytes = emit_byte_size_product(codegen.builder, count_64,
                                         ir.Constant(ir.IntType(64), element_size),
                                         name="total_bytes")

    data_ptr = emit_malloc(codegen, codegen.builder, total_bytes)

    string_struct_ptr_type = ir.PointerType(string_struct_type)
    return codegen.builder.bitcast(data_ptr, string_struct_ptr_type, name="typed_string_array")


def populate_string_array_from_argv(
    codegen: 'LLVMCodegen',
    argc: ir.Value,
    argv: ir.Value,
    target_array_data: ir.Value
) -> None:
    """Convert the C argv array to owned strings in the target array, each repaired to
    valid UTF-8."""
    builder = codegen.builder
    strlen_func = codegen.runtime.libc_strings.strlen

    def store_one(argv_i_ptr: ir.Value, index: ir.Value) -> None:
        argv_i = builder.load(argv_i_ptr, name="argv_i")
        strlen_result = builder.call(strlen_func, [argv_i], name="strlen_result")
        repaired = emit_utf8_repair(codegen, argv_i, strlen_result)
        builder.store(repaired, builder.gep(target_array_data, [index], name="string_slot"))

    emit_container_walk(codegen, argv, argc, store_one, prefix="argv")


def generate_argc_argv_conversion(codegen: 'LLVMCodegen', argc: ir.Value, argv: ir.Value) -> ir.Value:
    """Convert C-style argc/argv to Sushi string[] dynamic array."""
    builder = codegen.builder
    string_array_type = DynamicArrayType(BuiltinType.STRING)

    args_array_alloca = entry_alloca(builder, codegen.types.ll_type(string_array_type),
                                     "cmd_args_struct")

    typed_data_ptr = allocate_string_array_data(codegen, argc)

    data_ptr_ptr = gep_utils.gep_dynamic_array_data(codegen, args_array_alloca, "data_ptr_ptr")

    gep_utils.store_len(codegen, args_array_alloca, argc, builder=builder)
    gep_utils.store_cap(codegen, args_array_alloca, argc, builder=builder)
    builder.store(typed_data_ptr, data_ptr_ptr)  # data pointer

    populate_string_array_from_argv(codegen, argc, argv, typed_data_ptr)

    return args_array_alloca
