"""The table of the borrow matrix and its fixtures state the same thing
(tests/borrow/matrix/README).

Each program that `ROWS.toml` names exists, each fixture has a cell, and the codes of a cell
are the codes that its error program expects. The header of a fixture is one line that names
the cells that name the file, then directives. A cell states only what is true of the
language, so its fields are a closed set. One program is one file: two cells with the same
program name the same file. Each prelude that a fixture names exists.
"""
from __future__ import annotations

import re
import tomllib
from collections import Counter, defaultdict
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[1]
_MATRIX = _TESTS / "borrow" / "matrix"
_CELLS = tomllib.loads((_MATRIX / "ROWS.toml").read_text(encoding="utf-8"))["cell"]

_REQUIRED_FIELDS = {"id", "lists", "error", "success", "expect", "reason", "ruling", "note"}
_OPTIONAL_FIELDS = {"also"}

_EXACT_LINE = re.compile(r"^# EXPECT_ERROR_CODES_EXACT:(.*)$", re.MULTILINE)
_PRELUDE_LINE = re.compile(r"^# PRELUDE:\s*(\S+)\s*$", re.MULTILINE)
_DIRECTIVE = re.compile(r"# [A-Z][A-Z0-9_]{3,}\b")
_ONE_CELL = re.compile(r"# Matrix cell (\w+)([.,]) \S")
_CELLS_OF_ONE_PROGRAM = re.compile(r"# Matrix cells (\w+(?:, \w+)+)(\.) \S")


def _programs(cell: dict) -> list[str]:
    return [path for path in (cell["error"], cell["success"], *cell.get("also", [])) if path]


def _fixtures() -> list[str]:
    return sorted(path.relative_to(_MATRIX).as_posix()
                  for path in _MATRIX.rglob("test_*.sushi"))


def _text(path: str) -> str:
    return (_MATRIX / path).read_text(encoding="utf-8")


def _codes(text: str) -> Counter[str]:
    return Counter(re.split(r"[,\s]+", text.strip())) if text.strip() else Counter()


def _expected_codes(path: str) -> Counter[str]:
    lines = _EXACT_LINE.findall(_text(path))
    assert len(lines) == 1, f"{path}: {len(lines)} EXPECT_ERROR_CODES_EXACT lines, not 1"
    return _codes(lines[0])


def _header(path: str) -> list[str]:
    lines = _text(path).splitlines()
    return lines[:next(i for i, line in enumerate(lines) if not line.startswith("#"))]


def _program_text(path: str) -> str:
    """The preludes of a fixture and its own declarations."""
    lines = (line.rstrip() for line in _text(path).splitlines())
    return "\n".join(line for line in lines
                     if line and (_PRELUDE_LINE.match(line) or not line.lstrip().startswith("#")))


def test_the_table_and_the_fixtures_are_read():
    assert _CELLS and _fixtures()


def test_each_cell_has_its_own_id():
    repeated = [cell_id for cell_id, count in Counter(cell["id"] for cell in _CELLS).items()
                if count > 1]
    assert not repeated, f"ids of more than one cell: {repeated}"


def test_each_cell_has_the_fields_of_the_legend():
    unknown = Counter(field for cell in _CELLS
                      for field in cell.keys() - _REQUIRED_FIELDS - _OPTIONAL_FIELDS)
    assert not unknown, f"fields that the legend does not have: {dict(unknown)}"
    missing = {cell["id"]: sorted(_REQUIRED_FIELDS - cell.keys())
               for cell in _CELLS if _REQUIRED_FIELDS - cell.keys()}
    assert not missing, f"cells with a missing field: {missing}"


def test_each_named_program_exists():
    absent = [f"{cell['id']}: {path}" for cell in _CELLS for path in _programs(cell)
              if not (_MATRIX / path).is_file()]
    assert not absent, f"programs that do not exist: {absent}"


def test_each_fixture_has_a_cell():
    named = {path for cell in _CELLS for path in _programs(cell)}
    unnamed = [path for path in _fixtures() if path not in named]
    assert not unnamed, f"fixtures that no cell names: {unnamed}"


def test_the_header_of_a_fixture_is_one_line_and_its_directives():
    wrong = [path for path in _fixtures()
             if not _header(path) or _DIRECTIVE.match(_header(path)[0])
             or not all(_DIRECTIVE.match(line) for line in _header(path)[1:])
             or any(line.lstrip().startswith("#")
                    for line in _text(path).splitlines()[len(_header(path)):])]
    assert not wrong, f"more or less than one comment line beside the directives: {wrong}"


def test_each_prelude_that_a_fixture_names_exists():
    absent = [f"{path}: {prelude}" for path in _fixtures()
              for prelude in _PRELUDE_LINE.findall(_text(path))
              if not (_TESTS / prelude).is_file()]
    assert not absent, f"preludes that do not exist: {absent}"


def test_each_sushi_file_is_a_fixture_or_a_prelude():
    named = {_TESTS / prelude for path in _fixtures()
             for prelude in _PRELUDE_LINE.findall(_text(path))}
    unused = [str(path.relative_to(_MATRIX)) for path in _MATRIX.rglob("*.sushi")
              if not path.name.startswith("test_") and path not in named]
    assert not unused, f"files that are no fixture and that no fixture names: {unused}"


def _cells_of_the_header(path: str) -> list[tuple[str, str]]:
    match = _ONE_CELL.match(_header(path)[0]) or _CELLS_OF_ONE_PROGRAM.match(_header(path)[0])
    return [(cell_id, match[2]) for cell_id in match[1].split(", ")] if match else []


def test_the_header_of_a_fixture_names_its_cells():
    """The list of ids ends with a full stop in the header of an error or success program,
    and with a comma, before the words of the variant, in the header of an `also` program."""
    named = defaultdict(list)
    for cell in _CELLS:
        for path in filter(None, (cell["error"], cell["success"])):
            named[path].append((cell["id"], "."))
        for path in cell.get("also", []):
            named[path].append((cell["id"], ","))
    wrong = []
    for path in _fixtures():
        header = _cells_of_the_header(path)
        if sorted(header) != sorted(named[path]):
            wrong.append(f"{path}: the header names {header}, the table {named[path]}")
    assert not wrong, "\n".join(wrong)


def test_the_codes_of_a_cell_are_the_codes_of_its_error_program():
    wrong = []
    for cell in _CELLS:
        expected = _expected_codes(cell["error"]) if cell["error"] else Counter()
        if _codes(cell["expect"]) != expected:
            wrong.append(f"{cell['id']}: expect is {cell['expect']!r}, the file has "
                         f"{sorted(expected.elements())}")
    assert not wrong, "\n".join(wrong)


def test_each_also_program_adds_to_an_error_program_and_has_codes():
    """The table holds no codes for an `also` program: its header is the one place."""
    for cell in _CELLS:
        for path in cell.get("also", []):
            assert cell["error"], f"{cell['id']}: also, and no error program"
            assert _expected_codes(path), f"{path}: no expected code"


def test_a_cell_with_no_program_has_a_reason():
    silent = [cell["id"] for cell in _CELLS
              if not _programs(cell) and not cell["reason"].strip()]
    assert not silent, f"cells with no program and no reason: {silent}"


def test_no_two_fixtures_hold_the_same_program():
    by_text = defaultdict(list)
    for path in _fixtures():
        by_text[_program_text(path)].append(path)
    same = [paths for paths in by_text.values() if len(paths) > 1]
    assert not same, f"{len(same)} programs with more than one file:\n" + "\n".join(
        " = ".join(paths) for paths in same)
