"""The `opaque` marker of a struct is part of the interface that a dependent bakes in.

A unit outside the struct's unit may construct a plain struct and may not construct an
opaque one (CE3025). So the marker is part of the declaration's shape, and a change of
it must change the key of each dependent. The test builds the AST node by hand; it does
not start the compiler.
"""
from __future__ import annotations

from sushi_lang.compiler.fingerprint import _node_digest, _struct_signature
from sushi_lang.semantics.ast import StructDef, StructField
from sushi_lang.semantics.typesys import BuiltinType
from sushi_lang.internals.report import Span


def _builder(opaque: bool) -> StructDef:
    span = Span(line=1, col=8, end_line=1, end_col=14) if opaque else None
    return StructDef(loc=None, name="Builder",
                     fields=[StructField(ty=BuiltinType.I32, name="n")],
                     opaque_span=span)


def test_the_struct_signature_reads_the_marker():
    assert _struct_signature(_builder(True)) != _struct_signature(_builder(False))


def test_the_node_digest_reads_the_marker():
    assert _node_digest(_builder(True)) != _node_digest(_builder(False))
