"""`sushic --explain CODE` prints the registry entry of a code, wrapped for a terminal."""
from __future__ import annotations

import re

import pytest

from sushi_lang.compiler.cli import _parse_args, _validate_args
from sushi_lang.compiler.explain import render_explanation
from sushi_lang.internals.errors import REGISTRY
from sushi_lang.internals.report import Reporter
from sushi_lang.internals.styling import Palette

ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
PLAIN = Palette(False)


def _words(text: str) -> list[str]:
    return text.split()


@pytest.mark.parametrize("code", sorted(REGISTRY))
def test_each_code_prints_its_whole_description(code):
    message = REGISTRY[code]
    report = render_explanation(message, PLAIN, 80)
    head, body = report.split("\n", 1)
    assert head == f"{message.severity.value} [{code}] {message.category.value}"
    assert _words(body)[-len(_words(message.doc)):] == _words(message.doc)
    # Only a word that is longer than the line itself may go past the width.
    assert all(len(line) <= 80 or len(_words(line)) == 1 for line in report.split("\n"))


@pytest.mark.parametrize("code", sorted(REGISTRY))
def test_colour_changes_no_text(code):
    message = REGISTRY[code]
    painted = render_explanation(message, Palette(True), 80)
    assert painted != render_explanation(message, PLAIN, 80)
    assert ESCAPE.sub("", painted) == render_explanation(message, PLAIN, 80)


def test_a_runtime_text_shows_placeholders_and_not_printf_conversions():
    report = render_explanation(REGISTRY["RE2020"], PLAIN, 80)
    assert "array index {number} out of bounds for array of size {number}" in report
    assert "expected {text}" in render_explanation(REGISTRY["RE2023"], PLAIN, 80)


def _validated(*argv: str) -> tuple[str | None, list[tuple[str, str]]]:
    reporter = Reporter()
    args = _parse_args(list(argv))
    _validate_args(args, reporter)
    return args.explain, [(d.code, d.message) for d in reporter.items]


def test_the_code_is_read_in_any_case():
    assert _validated("--explain", "ce2405") == ("CE2405", [])


def test_the_colour_flag_has_an_effect():
    assert _validated("--explain", "CE2405", "--color", "never") == ("CE2405", [])


def test_an_unknown_code_is_one_error():
    _, found = _validated("--explain", "CE9999", "--lto")
    assert [code for code, _ in found] == ["CE3029"]


@pytest.mark.parametrize("argv,name", [
    (["app.sushi"], "app.sushi"),
    (["--lib"], "--lib"),
    (["-o", "x"], "-o"),
    (["--lto"], "--lto"),
    (["--clean-cache"], "--clean-cache"),
    (["--lib-info", "x.slib"], "--lib-info"),
])
def test_each_other_argument_has_no_effect(argv, name):
    _, found = _validated("--explain", "CE2405", *argv)
    assert [code for code, _ in found] == ["CW0003"]
    assert found[0][1].startswith(f"'{name}' has no effect with --explain")
