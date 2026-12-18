"""Make every icon file of the repository from the two master SVGs in this directory.

Run from the root of the repository:

    uv run --no-project --with resvg-py==0.5.0 python assets/icon/make_icons.py
"""

import shutil
from pathlib import Path

import resvg_py

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

MARK = HERE / "sushi.svg"
TILE = HERE / "sushi-tile.svg"

COPIES = [
    (TILE, "docs/assets/logo.svg"),
    (MARK, "docs/assets/favicon.svg"),
]

RASTERS = [
    (MARK, "docs/assets/favicon.png", 32),
    (MARK, "editor-support/vscode/icon.png", 128),
    (TILE, "editor-support/vscode/icon-tile.png", 256),
]


def main() -> None:
    for src, dest in COPIES:
        out = ROOT / dest
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        print(dest)
    for src, dest, size in RASTERS:
        out = ROOT / dest
        out.parent.mkdir(parents=True, exist_ok=True)
        png = resvg_py.svg_to_bytes(svg_path=str(src), width=size, height=size)
        out.write_bytes(bytes(png))
        print(f"{dest} ({size}x{size})")


if __name__ == "__main__":
    main()
