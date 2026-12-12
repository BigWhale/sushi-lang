"""`Self` has one substitution and one predicate, and it never reaches SLIR or the backend.

`ReceiverType` is the type kind of `Self` in a perk contract (PC1 of
`docs/design/perk-contracts.md`). `semantics/receiver.py` holds `substitute_receiver` and
`contains_receiver`, one call each over the type walk, so `Self` at any depth is reached
the way any other type is. A second reader that compared a type with `ReceiverType` by
hand would miss a nested `Self`: the matcher did, when it read only the top level of a
parameter.

The scan parses each module under `sushi_lang/` and finds each name `ReceiverType`. Only
the modules in `NAMERS` may name it, each for its reason. The backend names it nowhere.
The SLIR verifier (CE0158), the declaration table and the end of the analysis ask
`contains_receiver`.
"""
from __future__ import annotations

import ast
from pathlib import Path

from sushi_lang.semantics import typesys
from sushi_lang.semantics.generics.types import GenericTypeRef, TypePack
from sushi_lang.semantics.receiver import contains_receiver, substitute_receiver
from sushi_lang.semantics.type_walk import COMPOSITE_KINDS
from sushi_lang.semantics.typesys import (
    ArrayType, BuiltinType, DynamicArrayType, FunctionType, IteratorType, PointerType,
    ReceiverType, ReferenceType)

ROOT = Path(__file__).resolve().parents[2] / "sushi_lang"

#: module under `sushi_lang/` -> why it may name `ReceiverType`.
NAMERS = {
    "semantics/typesys.py": "the kind and the `Type` union",
    "semantics/receiver.py": "the one substitution and the one predicate",
    "semantics/ast_builder/types/user_defined.py": "the parse of the bare name `Self`",
    "semantics/passes/collect/perks.py": "the contracts of the predefined perks",
}


def _named_at(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines = [node.lineno for node in ast.walk(tree)
             if isinstance(node, ast.Name) and node.id == "ReceiverType"]
    lines += [node.lineno for node in ast.walk(tree)
              if isinstance(node, ast.alias) and node.name == "ReceiverType"]
    return lines


def test_only_the_seam_names_the_kind():
    hits = [f"{rel}:{line}" for path in sorted(ROOT.rglob("*.py"))
            if (rel := path.relative_to(ROOT).as_posix()) not in NAMERS
            for line in _named_at(path)]
    assert hits == [], (
        "a module names ReceiverType outside the seam; ask contains_receiver or "
        "substitute_receiver (semantics/receiver.py):\n" + "\n".join(hits))


def test_each_namer_still_names_it():
    stale = [rel for rel in NAMERS if not _named_at(ROOT / rel)]
    assert stale == [], f"NAMERS holds a module that no longer names the kind: {stale}"


def test_the_backend_never_names_it():
    hits = [path.relative_to(ROOT).as_posix() for path in sorted((ROOT / "backend").rglob("*.py"))
            if "ReceiverType" in path.read_text(encoding="utf-8")
            or "contains_receiver" in path.read_text(encoding="utf-8")]
    assert hits == [], f"the backend reads Self, which never reaches it: {hits}"


def test_the_slir_verifier_and_the_declaration_table_ask_the_predicate():
    for rel in ("semantics/slir/verify.py", "semantics/decl_table.py",
                "semantics/semantic_analyzer.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "receiver" in text, f"{rel} lost its check that no Self reaches it"


def _holding(held) -> dict[str, object]:
    """One value per composite kind of the walk, each holding `held` one level down."""
    return {
        "ArrayType": ArrayType(base_type=held, size=2),
        "DynamicArrayType": DynamicArrayType(base_type=held),
        "ReferenceType": ReferenceType(held, typesys.BorrowMode.PEEK),
        "PointerType": PointerType(pointee_type=held),
        "IteratorType": IteratorType(element_type=held),
        "FunctionType": FunctionType(param_types=(held,), ok_type=held, err_type=None),
        "GenericTypeRef": GenericTypeRef(base_name="Maybe", type_args=(held,)),
        "TypePack": TypePack(types=(held,)),
    }


def test_every_composite_kind_is_covered_here():
    assert set(_holding(ReceiverType())) == set(COMPOSITE_KINDS)


def test_the_predicate_finds_self_at_every_depth():
    for kind, value in _holding(ReceiverType()).items():
        assert contains_receiver(value), f"contains_receiver missed Self in {kind}"
        nested = DynamicArrayType(base_type=value)
        assert contains_receiver(nested), f"contains_receiver missed Self two levels in {kind}"
    for kind, value in _holding(BuiltinType.I32).items():
        assert not contains_receiver(value), f"contains_receiver found Self in {kind}"


def test_the_substitution_fills_self_in_at_every_depth():
    target = BuiltinType.I64
    for kind, value in _holding(ReceiverType()).items():
        filled = substitute_receiver(DynamicArrayType(base_type=value), target)
        assert not contains_receiver(filled), f"substitute_receiver left Self in {kind}"
        assert filled == DynamicArrayType(base_type=_holding(target)[kind]), kind


def test_the_substitution_keeps_a_type_with_no_self():
    for kind, value in _holding(BuiltinType.I32).items():
        assert substitute_receiver(value, BuiltinType.I64) is value, kind
