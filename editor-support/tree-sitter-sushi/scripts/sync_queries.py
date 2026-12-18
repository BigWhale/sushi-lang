"""Write queries/highlights.scm of the grammar from the Zed highlight query.

Zed applies the last pattern that matches a node. The tree-sitter CLI and most other
editors apply the first one. This script writes the Zed patterns in the opposite order,
so that the two files give the same highlights. Run it after a change to the Zed file:

    uv run python editor-support/tree-sitter-sushi/scripts/sync_queries.py
"""

from __future__ import annotations

from pathlib import Path

GRAMMAR_DIR = Path(__file__).resolve().parent.parent
SOURCE = GRAMMAR_DIR.parent / "zed" / "languages" / "sushi" / "highlights.scm"
TARGET = GRAMMAR_DIR / "queries" / "highlights.scm"
HEADER = (
    "; Generated from editor-support/zed/languages/sushi/highlights.scm by\n"
    "; scripts/sync_queries.py. Do not edit. The FIRST pattern that matches a node applies.\n"
)


def patterns(text: str) -> list[str]:
    blocks = [block.strip("\n") for block in text.split("\n\n")]
    kept = []
    for block in blocks:
        lines = [line for line in block.splitlines() if not line.startswith(";")]
        if lines:
            kept.append("\n".join(lines))
    return kept


def main() -> None:
    blocks = patterns(SOURCE.read_text(encoding="utf-8"))
    TARGET.write_text(HEADER + "\n" + "\n\n".join(reversed(blocks)) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
