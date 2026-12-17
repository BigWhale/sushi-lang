"""Keep the VS Code and JetBrains TextMate grammars aligned with grammar.lark.

The TextMate grammars are outside the compiler pipeline, so language changes can
drift silently. This suite validates both grammars:
  - Both files parse cleanly and compile all regular expressions.
  - Both grammars share the same top-level include order and repository keys.
  - Every lowercase keyword in `sushi_lang/grammar.lark` is recognized.
  - Precedence-sensitive syntax (doc blocks, escapes, operators, declarations,
    numeric bases, tuple indices, method names, and never/blank markers) matches
    the expected scopes.
"""
from __future__ import annotations

import json
import plistlib
import re
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GRAMMAR_LARK = PROJECT_ROOT / "sushi_lang" / "grammar.lark"
VSCODE_TM = PROJECT_ROOT / "editor-support" / "vscode" / "sushi.tmLanguage.json"
VSCODE_LANG_CFG = PROJECT_ROOT / "editor-support" / "vscode" / "language-configuration.json"
JETBRAINS_TM = (
    PROJECT_ROOT
    / "editor-support"
    / "jetbrains"
    / "Sushi.tmbundle"
    / "Syntaxes"
    / "Sushi.tmLanguage"
)

# Grammar words that are deliberately not standalone keywords:
#   lib -- a path segment inside `use <lib/name>`, an ordinary identifier elsewhere.
_NOT_KEYWORDS = {"lib"}


def _load_vscode() -> dict[str, Any]:
    return json.loads(VSCODE_TM.read_text(encoding="utf-8"))


def _load_jetbrains() -> dict[str, Any]:
    return plistlib.loads(JETBRAINS_TM.read_bytes())


def _grammar_words() -> set[str]:
    """Every lowercase word spelled in grammar.lark as a terminal or inline literal."""
    text = GRAMMAR_LARK.read_text(encoding="utf-8")
    words = set(re.findall(r"/([a-z_][a-z_0-9]*)\\b/", text))
    words |= set(re.findall(r'"([a-z_][a-z_0-9]*)"', text))
    return words


def _iter_rules(node: Any):
    if isinstance(node, dict):
        if "match" in node or "begin" in node:
            yield node
        for value in node.values():
            yield from _iter_rules(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_rules(item)


def _expand_patterns(grammar: dict[str, Any], patterns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    repository = grammar["repository"]
    for item in patterns:
        if "include" in item:
            target = item["include"]
            if target == "$self":
                continue
            assert target.startswith("#"), f"unexpected include target: {target}"
            section_key = target[1:]
            assert section_key in repository, f"missing repository key: {section_key}"
            expanded.extend(_expand_patterns(grammar, repository[section_key]["patterns"]))
        else:
            expanded.append(item)
    return expanded


def _tokenize_line(grammar: dict[str, Any], line: str) -> list[tuple[str, str]]:
    """Lightweight single-line TextMate tokenizer for precedence verification.

    Applies top-level rules in declaration order, choosing the earliest match on
    the remaining line (ties broken by rule order, matching Oniguruma/TextMate).
    """
    rules = _expand_patterns(grammar, grammar["patterns"])
    compiled: list[tuple[re.Pattern[str], dict[str, Any]]] = []
    for rule in rules:
        pattern = rule.get("match") or rule.get("begin")
        assert pattern is not None
        compiled.append((re.compile(pattern), rule))

    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(line):
        best_match = None
        best_rule = None
        best_start = len(line) + 1
        for regex, rule in compiled:
            m = regex.search(line, pos)
            if m is None:
                continue
            if m.start() < best_start:
                best_start = m.start()
                best_match = m
                best_rule = rule
                if best_start == pos:
                    break
        if best_match is None or best_rule is None:
            break

        if "begin" in best_rule:
            end_re = re.compile(best_rule["end"])
            end_m = end_re.search(line, best_match.end())
            end_pos = end_m.end() if end_m else len(line)
            scope = best_rule.get("name", "")
            tokens.append((scope, line[best_match.start():end_pos]))
            pos = max(end_pos, best_match.start() + 1)
            continue

        captures = best_rule.get("captures")
        if captures:
            emitted = False
            for idx_str, cap_info in sorted(captures.items(), key=lambda kv: int(kv[0])):
                idx = int(idx_str)
                text = best_match.group(idx)
                if text:
                    tokens.append((cap_info["name"], text))
                    emitted = True
            if not emitted and best_rule.get("name"):
                tokens.append((best_rule["name"], best_match.group(0)))
        else:
            tokens.append((best_rule.get("name", ""), best_match.group(0)))
        pos = max(best_match.end(), best_match.start() + 1)
    return tokens


@pytest.mark.parametrize("name,loader", [("vscode", _load_vscode), ("jetbrains", _load_jetbrains)])
def test_all_regexes_compile(name: str, loader):
    grammar = loader()
    assert grammar["scopeName"] == "source.sushi"
    for rule in _iter_rules(grammar):
        for key in ("match", "begin", "end"):
            if key in rule:
                re.compile(rule[key])


def test_language_configuration_is_valid_json():
    cfg = json.loads(VSCODE_LANG_CFG.read_text(encoding="utf-8"))
    assert cfg["comments"]["lineComment"] == "#"
    opens = {pair["open"] for pair in cfg["autoClosingPairs"]}
    assert {'"', "'", "(", "[", "{"}.issubset(opens)


def test_vscode_and_jetbrains_have_matching_structure():
    vs = _load_vscode()
    jb = _load_jetbrains()
    assert vs["patterns"] == jb["patterns"]
    assert list(vs["repository"].keys()) == list(jb["repository"].keys())


@pytest.mark.parametrize("name,loader", [("vscode", _load_vscode), ("jetbrains", _load_jetbrains)])
def test_every_grammar_keyword_is_highlighted(name: str, loader):
    grammar = loader()
    missing: list[str] = []
    for word in sorted(_grammar_words() - _NOT_KEYWORDS):
        toks = _tokenize_line(grammar, word)
        if not any(text == word and scope for scope, text in toks):
            missing.append(word)
    assert not missing, f"{name} grammar does not highlight: {missing}"


@pytest.mark.parametrize("name,loader", [("vscode", _load_vscode), ("jetbrains", _load_jetbrains)])
@pytest.mark.parametrize("literal,expected_prefix", [
    ("42", "constant.numeric.integer."),
    ("1_000_000", "constant.numeric.integer."),
    ("0xDEAD_BEEF", "constant.numeric.hex."),
    ("0b1010_0101", "constant.numeric.binary."),
    ("0o755", "constant.numeric.octal."),
    ("3.141_592", "constant.numeric.float."),
    ("1.5e-3", "constant.numeric.float."),
    ("1e10", "constant.numeric.float."),
    ("2_5e1_0", "constant.numeric.float."),
    ("a'/'", "constant.character.byte."),
    (r"a'\n'", "constant.character.byte."),
    (r"a'\xff'", "constant.character.byte."),
    ("'a'", "constant.character."),
    (r"'\n'", "constant.character."),
    (r"'\u0041'", "constant.character."),
])
def test_literals_highlight_as_single_token(name: str, loader, literal: str, expected_prefix: str):
    grammar = loader()
    toks = _tokenize_line(grammar, literal)
    assert len(toks) == 1, f"{name}: {literal!r} split into {toks}"
    assert toks[0][1] == literal
    assert toks[0][0].startswith(expected_prefix), f"{name}: {literal!r} got {toks[0][0]}"


@pytest.mark.parametrize("name,loader", [("vscode", _load_vscode), ("jetbrains", _load_jetbrains)])
def test_precedence_and_contextual_rules(name: str, loader):
    grammar = loader()

    # Doc block beats single-line # comment.
    toks = _tokenize_line(grammar, "##: One-liner doc. :##")
    assert toks == [("comment.block.documentation.sushi", "##: One-liner doc. :##")]

    # Import path keeps `error` as import path, not declaration keyword.
    toks = _tokenize_line(grammar, "public use <io/error> as io_err")
    assert ("string.unquoted.import.sushi", "io/error") in toks
    assert ("entity.name.namespace.sushi", "io_err") in toks

    # Operators keep longest-match precedence.
    assert ("keyword.operator.comparison.sushi", "==") in _tokenize_line(grammar, "a == b")
    assert ("keyword.operator.arrow.sushi", "->") in _tokenize_line(grammar, "fn(i32) -> i32")
    assert ("keyword.operator.spread.sushi", "...") in _tokenize_line(grammar, "run(cmd, args...)")
    assert ("keyword.operator.range.sushi", "..=") in _tokenize_line(grammar, "0..=9")
    assert ("keyword.operator.range.sushi", "..") in _tokenize_line(grammar, "xs[1..3]")
    assert ("keyword.operator.try.sushi", "??") in _tokenize_line(grammar, "let i32 x = f()??")
    assert ("keyword.operator.logical.sushi", "&&") in _tokenize_line(grammar, "a && b")
    assert ("keyword.operator.logical.sushi", "||") in _tokenize_line(grammar, "a || b")
    assert ("keyword.operator.logical.sushi", "^^") in _tokenize_line(grammar, "a ^^ b")

    # Declarations beat generic keywords, including generic @(...) forms.
    fn_toks = _tokenize_line(grammar, "fn id@(T)(nom T x) T:")
    assert any(t == "id" and "entity.name.function" in s for s, t in fn_toks)
    assert ("storage.modifier.ownership.sushi", "nom") in fn_toks
    assert ("punctuation.definition.generic.sushi", "@") in fn_toks

    opaque_toks = _tokenize_line(grammar, "public opaque struct Box@(T):")
    assert any(t == "opaque" and "keyword." in s for s, t in opaque_toks)
    assert ("entity.name.type.struct.sushi", "Box") in opaque_toks

    perk_toks = _tokenize_line(grammar, "perk Tagged: Named:")
    assert ("entity.name.type.interface.sushi", "Tagged") in perk_toks

    err_toks = _tokenize_line(grammar, "error ParseError:")
    assert ("entity.name.type.enum.sushi", "ParseError") in err_toks

    # Contextual `link` highlights only inside unsafe external header.
    ffi_toks = _tokenize_line(grammar, 'unsafe external "C" link "z" as zlib because "crc":')
    assert any(t == "link" and "keyword." in s for s, t in ffi_toks)
    plain_toks = _tokenize_line(grammar, "let i32 link = 1")
    assert not any(t == "link" and "keyword." in s for s, t in plain_toks)

    # Method names `.extend(` and `.new(` highlight as methods, not keywords.
    ext_call = _tokenize_line(grammar, "a.extend(b)")
    assert any(t == "extend" and "function" in s for s, t in ext_call)
    new_call = _tokenize_line(grammar, "List.new()")
    assert any(t == "new" and "function" in s for s, t in new_call)

    # Indexing does not highlight variable as a type.
    idx_toks = _tokenize_line(grammar, "arr[0]")
    assert not any(t == "arr" and "storage.type" in s for s, t in idx_toks)

    # Tuple indexing does not become a float.
    tup_toks = _tokenize_line(grammar, "nested.0.1")
    assert ("constant.numeric.integer.sushi", "0") in tup_toks
    assert ("constant.numeric.integer.sushi", "1") in tup_toks
    assert not any("float" in s for s, _ in tup_toks)

    # Blank `~` and never `!` vs bitwise `~` and logical `!`.
    assert ("storage.type.blank.sushi", "~") in _tokenize_line(grammar, "fn noop() ~:")
    assert ("storage.type.blank.sushi", "~") in _tokenize_line(grammar, "return Result.Ok(~)")
    assert ("keyword.operator.bitwise.sushi", "~") in _tokenize_line(grammar, "let u32 m = ~x")
    assert ("storage.type.never.sushi", "!") in _tokenize_line(grammar, "fn fail(string s) !:")
    assert ("storage.type.never.sushi", "!") in _tokenize_line(grammar, 'fn exit(i32 c) ! = "exit"')
    assert ("keyword.operator.logical.sushi", "!") in _tokenize_line(grammar, "if (!flag):")

    # Enum variants on built-in and error types.
    res_toks = _tokenize_line(grammar, "return Result.Ok(42)")
    assert any(t == "Ok" and ("variant" in s or "enum" in s) for s, t in res_toks)
    ferr_toks = _tokenize_line(grammar, "return Result.Err(FileError.NotFound)")
    assert any(t == "NotFound" and ("variant" in s or "enum" in s) for s, t in ferr_toks)


def test_string_escape_rule_matches_escaped_braces_before_interpolation():
    for loader in (_load_vscode, _load_jetbrains):
        grammar = loader()
        dqs = grammar["repository"]["strings"]["patterns"][2]
        escape_rule = dqs["patterns"][0]
        interp_rule = dqs["patterns"][1]
        assert escape_rule["name"] == "constant.character.escape.sushi"
        assert interp_rule["begin"] == r"\{"
        esc_re = re.compile(escape_rule["match"])
        for seq in (r"\n", r"\t", r"\r", r"\0", r"\\", r"\"", r"\'", r"\{", r"\}", r"\x41", r"\u0041"):
            m = esc_re.fullmatch(seq)
            assert m is not None, f"escape {seq!r} not matched"
