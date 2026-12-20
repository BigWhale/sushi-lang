"""Sushi Standard Library Build Script"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from sushi_lang.backend.platform_detect import get_current_platform


def build_all(platform_name: str, quiet: bool = False) -> None:
    """Build every stdlib unit for the given platform into dist/{platform_name}/."""
    script_dir = Path(__file__).parent.resolve()  # sushi_stdlib/
    platform_dir = script_dir / "dist" / platform_name

    if not quiet:
        print(f"Building stdlib for {platform_name}...")
        print(f"Output directory: {platform_dir}")
        print()

    # Note: core/results and core/maybe use inline emission only
    # They are not built as stdlib units because monomorphizing for
    # all possible user types is impractical.

    from sushi_lang.backend.stdlib_builder import (
        write_build_marker, write_symbol_manifest,
    )
    # The manifest before the marker: the marker is the freshness token, so a build
    # that dies in between leaves no marker and the next compile rebuilds.
    write_symbol_manifest(platform_name, set())
    write_build_marker(platform_name)


def main():
    """Build all stdlib units for the current or specified platform."""
    parser = argparse.ArgumentParser(description="Sushi Standard Library Build Script")
    parser.add_argument(
        "--platform",
        choices=["darwin", "linux"],
        default=None,
        help="Target platform for output directory (default: auto-detect)",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("Sushi Standard Library Build Script")
    print("=" * 60)
    print()

    platform = get_current_platform()
    print(f"Detected platform: {platform.triple}")
    print(f"  Architecture: {platform.arch}")
    print(f"  OS: {platform.os}")
    print(f"  Vendor: {platform.vendor}")
    if platform.abi:
        print(f"  ABI: {platform.abi}")
    print()

    if args.platform:
        platform_name = args.platform
    elif platform.is_darwin:
        platform_name = "darwin"
    elif platform.is_linux:
        platform_name = "linux"
    else:
        print(f"ERROR: Unsupported platform: {platform.os}")
        print("       Currently supported platforms: darwin (macOS), linux")
        sys.exit(1)

    build_all(platform_name)

    platform_dir = Path(__file__).parent.resolve() / "dist" / platform_name
    print()
    print("=" * 60)
    print("✓ Stdlib build complete!")
    print(f"  Platform: {platform_name}")
    print(f"  Artifacts: {platform_dir}")
    print("=" * 60)


if __name__ == "__main__":
    main()
