#!/usr/bin/env python3
"""Print the program that the runner compiles for one fixture: its text and its preludes.

    python tests/show_fixture.py tests/borrow/matrix/timing/test_mx_c8scope.sushi > /tmp/t.sushi
    ./sushic /tmp/t.sushi -o /tmp/t
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from test_metadata import PreludeError, fixture_program, parse_test_metadata


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fixture", type=Path, help="the path of the fixture")
    parser.add_argument("--tests-dir", type=Path, default=Path(__file__).resolve().parent,
                        help="the directory that a PRELUDE path is relative to")
    args = parser.parse_args()
    if not args.fixture.is_file():
        print(f"no fixture at {args.fixture}", file=sys.stderr)
        return 2
    metadata = parse_test_metadata(args.fixture)
    if metadata.directive_errors:
        print("; ".join(metadata.directive_errors), file=sys.stderr)
        return 2
    try:
        program = fixture_program(args.fixture, metadata.preludes, args.tests_dir)
    except PreludeError as e:
        print(e, file=sys.stderr)
        return 2
    sys.stdout.buffer.write(program)
    return 0


if __name__ == "__main__":
    sys.exit(main())
