"""One namespace behind a type's dot, and one seam that answers for it (#542).

Three gates:
  - the DECLARATION carries the marker and no receiver, for every target kind,
  - the shared predicates answer for every type kind, the built-ins included,
  - every refusal fires as ONE diagnostic, and no cell reports anything else.
"""
from __future__ import annotations


from sushi_lang.semantics.statics import (
    BUILTIN_STATICS,
    BUILTIN_TYPE_NAMES,
    is_builtin_static,
    names_a_type,
)
from sushi_lang.semantics.typesys import BuiltinType


# 2. The shared type-name predicate

def test_every_primitive_but_blank_is_a_type_name():
    assert BUILTIN_TYPE_NAMES == {ty.value for ty in BuiltinType} - {"~"}


def test_a_declared_name_of_any_kind_is_a_type_name():
    assert names_a_type("i32")
    assert names_a_type("Box", structs={"Box"})
    assert names_a_type("Sign", enums={"Sign"})
    assert names_a_type("Cage", generic_structs={"Cage"})
    assert names_a_type("Maybe", generic_enums={"Maybe"})
    assert not names_a_type("Box")


def test_the_builtin_statics_are_named_in_one_table():
    """Ruling R3: one table, so the general path DEFERS rather than refusing."""
    assert is_builtin_static("List", "new")
    assert is_builtin_static("List", "with_capacity")
    assert is_builtin_static("HashMap", "new")
    assert is_builtin_static("Own", "alloc")
    assert is_builtin_static("f64", "from_bits")
    assert is_builtin_static("string", "from_bytes")
    assert not is_builtin_static("List", "push")
    assert not is_builtin_static("Box", "new")
    assert not is_builtin_static(None, "new")
    assert set(BUILTIN_STATICS) == {"List", "HashMap", "Own", "Iterator", "f64", "f32",
                                    "string", "char", "i8", "i16", "i32", "i64",
                                    "u8", "u16", "u32", "u64"}


def test_every_primitive_name_stands_before_a_dot():
    """Q15 (#1475): each primitive type name is an expression atom, so a static of any
    primitive (`i32.zero()`, `bool.default()`) has a spelling. A source scan of the
    grammar, never a parse."""
    import re
    from pathlib import Path

    grammar = (Path(__file__).resolve().parents[2] / "sushi_lang" / "grammar.lark").read_text(
        encoding="utf-8")
    atoms = set(re.findall(r'\|\s*"([a-z0-9]+)"\s*->\s*\1_name\b', grammar))
    assert atoms == BUILTIN_TYPE_NAMES - {"!"}


def test_names_a_type_stays_table_only():
    """#1475: a type parameter before a dot (`T.default()`) is a type name in the SCOPE
    pass alone, which knows the body in progress. The shared predicate reads the tables
    and nothing else, so it takes no list of type parameters."""
    import inspect
    assert set(inspect.signature(names_a_type).parameters) == {
        "name", "structs", "enums", "generic_structs", "generic_enums"}
    assert not names_a_type("T")


def test_the_type_a_receiver_name_stands_for_is_a_field_of_the_call():
    """#1475: the copy of a template writes the type argument into the call, because
    `Box@(i32)`, `i32[]` and a type behind an alias have no bare-name spelling."""
    from dataclasses import fields
    from sushi_lang.semantics.ast import DotCall
    assert "receiver_type" in {f.name for f in fields(DotCall)}
