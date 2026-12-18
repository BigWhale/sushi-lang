"""Parse every Sushi source of the repository with the tree-sitter grammar.

The gate fails when a parse tree has an ERROR or a MISSING node. A fixture that expects
a parser error (a CE6xxx code in an EXPECT_ERROR_CODE directive) is not parsed: its
source is not valid syntax on purpose. The script does not run the Sushi compiler.

The gate also fails when queries/highlights.scm is not a copy of the Zed highlight query.

Run it from the repository root:

    uv run python editor-support/tree-sitter-sushi/scripts/check_corpus.py
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

GRAMMAR_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = GRAMMAR_DIR.parent.parent
ROOTS = ("tests", "docs", "sushi_lang/sushi_stdlib/src_sushi", "editor-support")
# Sources that the grammar does not parse, and why. The compiler reads them with a
# lexer callback or a hole scanner that a tree-sitter grammar does not have.
KNOWN = {
    "tests/diagnostics/doc_delimiter_in_hole/test_doc_delimiter_in_a_hole.sushi":
        "a doc-block delimiter in an interpolation hole; the compiler ignores it there",
    "tests/strings/interpolation_refusal/test_err_unterminated_interpolation.sushi":
        "a `{` that opens no closed hole is text; the compiler refuses it with CE2026",
}
FAILURE = re.compile(r"^(\S.*?)\s+Parse:.*\((ERROR|MISSING)(.*)\)\s*$")
PARSER_ERROR = re.compile(r"#\s*EXPECT_ERROR_CODES?(?:_EXACT)?:.*\bCE6\d{3}\b")


def expects_parser_error(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="replace")
    return any(PARSER_ERROR.search(line) for line in text.splitlines()[:40])


def sources() -> tuple[list[Path], list[Path]]:
    parsed, skipped = [], []
    for root in ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.sushi")):
            if "node_modules" in path.parts or not path.is_file():
                continue
            (skipped if expects_parser_error(path) else parsed).append(path)
    return parsed, skipped


ZED_HIGHLIGHTS = GRAMMAR_DIR.parent / "zed" / "languages" / "sushi" / "highlights.scm"
HIGHLIGHTS = GRAMMAR_DIR / "queries" / "highlights.scm"


def main() -> int:
    if HIGHLIGHTS.read_bytes() != ZED_HIGHLIGHTS.read_bytes():
        print(f"FAIL {HIGHLIGHTS.relative_to(REPO_ROOT)} is not a copy of "
              f"{ZED_HIGHLIGHTS.relative_to(REPO_ROOT)}")
        return 1
    parsed, skipped = sources()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as listing:
        listing.write("\n".join(str(p) for p in parsed) + "\n")
    result = subprocess.run(
        ["npx", "--no-install", "tree-sitter", "parse", "--quiet", "--paths", listing.name],
        cwd=GRAMMAR_DIR,
        capture_output=True,
        text=True,
    )
    Path(listing.name).unlink()
    failures = [
        match.groups() for match in map(FAILURE.match, result.stdout.splitlines()) if match
    ]
    if result.returncode not in (0, 1):
        sys.stderr.write(result.stdout + result.stderr)
        return 2
    unexpected = 0
    for file, kind, where in failures:
        rel = Path(file).relative_to(REPO_ROOT).as_posix()
        if rel in KNOWN:
            print(f"KNOWN {rel}: {KNOWN[rel]}")
        else:
            unexpected += 1
            print(f"FAIL {rel} {kind}{where}")
    print(f"parsed {len(parsed)} files, skipped {len(skipped)} parser-error fixtures, "
          f"{unexpected} failures, {len(failures) - unexpected} known")
    return 1 if unexpected else 0


if __name__ == "__main__":
    sys.exit(main())
