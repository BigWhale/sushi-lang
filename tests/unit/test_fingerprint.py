"""Unit tests for semantic fingerprinting (compiler/fingerprint.py)."""
from __future__ import annotations

from sushi_lang.compiler.fingerprint import compute_lib_fingerprint


# library fingerprints

def test_lib_fingerprint_changes_with_content(tmp_path):
    slib = tmp_path / "lib.slib"
    slib.write_bytes(b"LIB1")
    fp1 = compute_lib_fingerprint(slib)
    slib.write_bytes(b"LIB2")
    assert compute_lib_fingerprint(slib) != fp1


# Stdlib generator-source coverage (regression: silently-skipped dead path)

def test_stdlib_generator_sources_all_exist():
    """Every path the stdlib source fingerprint hashes must exist. The hasher silently skips
    missing paths, so a generator that moves (types/primitives.py became the types/primitives/
    package) drops out of the digest without a trace - and editing it no longer invalidates the
    shipped .bc.
    """
    from sushi_lang.compiler.fingerprint import _stdlib_generator_sources

    sources = _stdlib_generator_sources()
    missing = [str(p) for p in sources if not p.exists()]
    assert not missing, f"fingerprinted generator sources do not exist: {missing}"
