"""The quick test of a stdlib module reads the types that the module declares.

`may_declare_methods` skips a `public extend` line whose target is a type of the module
itself. `_DECLARED_TYPE` finds those types in the source TEXT. Each declaration form must
match, or a method of the module's own type counts as a method of a built-in type, and a
build parses the module for nothing. The test reads text only.
"""
from __future__ import annotations

from sushi_lang.semantics.stdlib_registry import _DECLARED_TYPE, may_declare_methods

_FORMS = {
    "public struct Builder:": "Builder",
    "public opaque struct Builder:": "Builder",
    "struct Builder:": "Builder",
    "public enum Shape:": "Shape",
    "public error ParseError:": "ParseError",
}


def test_each_declaration_form_names_its_type():
    for line, name in _FORMS.items():
        assert _DECLARED_TYPE.findall(line + "\n") == [name], line


def test_a_method_of_the_modules_own_opaque_type_is_not_on_a_built_in_type():
    source = ("public opaque struct Builder:\n    i32 n\n\n"
              "public extend Builder push(i32 v) ~:\n")
    assert not may_declare_methods(source, {"push"})
