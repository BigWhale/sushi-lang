"""The seed of the scalar hashes: one random number for each process (#1574).

Each scalar hash starts from the seed, so a person who chooses the keys of a `HashMap`
cannot choose keys that collide. The first hash of the process makes the seed: from the
environment variable `SUSHI_HASH_SEED` when it is a decimal number, else from
`getentropy()`. The global is `weak`, so every unit of a program reads one seed.
"""
from __future__ import annotations

import llvmlite.ir as ir

from sushi_lang.backend.memory.allocas import entry_alloca
from sushi_lang.backend.string_constants import text_global
from sushi_lang.backend.types.hash_utils import STRING_HASH_K0, STRING_HASH_SEED
from sushi_lang.sushi_stdlib.src.libc_declarations import declare_libc

SEED_VARIABLE = "SUSHI_HASH_SEED"
_SEED_SYMBOL = "__sushi_hash_seed"
_MAKE_SYMBOL = "__sushi_make_hash_seed"

_I8 = ir.IntType(8)
_I32 = ir.IntType(32)
_I64 = ir.IntType(64)


def emit_hash_seed(module: ir.Module, builder: ir.IRBuilder) -> ir.Value:
    """The seed of the process, made at the first call. It is never 0: a 0 in the global
    says that no seed exists yet."""
    seed_global = _seed_global(module)
    seed = builder.load(seed_global, name="hash_seed")
    before = builder.block
    make = builder.append_basic_block("make_seed")
    ready = builder.append_basic_block("seed_ready")
    missing = builder.icmp_unsigned("==", seed, ir.Constant(_I64, 0))
    builder.cbranch(missing, make, ready).set_weights([1, 1 << 20])

    builder.position_at_end(make)
    made = builder.call(_make_seed(module), [], name="made_seed")
    builder.branch(ready)

    builder.position_at_end(ready)
    result = builder.phi(_I64, name="seed")
    result.add_incoming(seed, before)
    result.add_incoming(made, make)
    return result


def _seed_global(module: ir.Module) -> ir.GlobalVariable:
    existing = module.globals.get(_SEED_SYMBOL)
    if isinstance(existing, ir.GlobalVariable):
        return existing
    seed = ir.GlobalVariable(module, _I64, name=_SEED_SYMBOL)
    seed.linkage = "weak"
    seed.initializer = ir.Constant(_I64, 0)
    return seed


def _make_seed(module: ir.Module) -> ir.Function:
    """Get or emit `i64 __sushi_make_hash_seed()`: make the seed, keep it and answer it."""
    from sushi_lang.backend.functions.signature import call_signature

    existing = module.globals.get(_MAKE_SYMBOL)
    if isinstance(existing, ir.Function):
        return existing
    fn = ir.Function(module, call_signature(_I64, []).function_type, name=_MAKE_SYMBOL)
    fn.linkage = "linkonce_odr"
    for attribute in ("nounwind", "noinline", "cold"):
        fn.attributes.add(attribute)
    i8_ptr = _I8.as_pointer()
    zero32 = ir.Constant(_I32, 0)

    entry = fn.append_basic_block("entry")
    parse = fn.append_basic_block("parse")
    fixed = fn.append_basic_block("fixed")
    random = fn.append_basic_block("random")
    keep = fn.append_basic_block("keep")

    b = ir.IRBuilder(entry)
    end_slot = entry_alloca(b, i8_ptr, name="end")
    random_slot = entry_alloca(b, _I64, name="random")
    # When getentropy() fails, the stack address is the only value that can differ.
    b.store(b.ptrtoint(random_slot, _I64), random_slot)
    name = text_global(module, ".hash_seed_variable", SEED_VARIABLE, nul=True)
    text = b.call(declare_libc(module, "getenv"), [b.gep(name, [zero32, zero32])], name="text")
    b.cbranch(b.icmp_unsigned("==", text, ir.Constant(i8_ptr, None)), random, parse)

    b.position_at_end(parse)
    number = b.call(declare_libc(module, "strtoull"), [text, end_slot, ir.Constant(_I32, 10)],
                    name="number")
    end = b.load(end_slot)
    whole = b.and_(b.icmp_unsigned("!=", end, text),
                   b.icmp_unsigned("==", b.load(end), ir.Constant(_I8, 0)), name="whole")
    b.cbranch(whole, fixed, random)

    b.position_at_end(fixed)
    spread = b.mul(number, ir.Constant(_I64, STRING_HASH_K0), name="spread")
    b.branch(keep)

    b.position_at_end(random)
    b.call(declare_libc(module, "getentropy"),
           [b.bitcast(random_slot, i8_ptr), ir.Constant(_I64, 8)])
    drawn = b.load(random_slot, name="drawn")
    b.branch(keep)

    b.position_at_end(keep)
    raw = b.phi(_I64, name="raw")
    raw.add_incoming(spread, fixed)
    raw.add_incoming(drawn, random)
    mixed = b.xor(raw, ir.Constant(_I64, STRING_HASH_SEED))
    seed = b.select(b.icmp_unsigned("==", mixed, ir.Constant(_I64, 0)),
                    ir.Constant(_I64, STRING_HASH_SEED), mixed, name="seed")
    b.store(seed, _seed_global(module))
    b.ret(seed)
    return fn
