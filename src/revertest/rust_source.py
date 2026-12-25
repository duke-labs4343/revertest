"""What sets Rust apart from the other languages in `brace_source`.

Signatures can go on after the parameters, a quote can start a lifetime, and tests often live in
the same file as the code.
"""

from __future__ import annotations

import re

from revertest.diff import Hunk, split_lines

FUNCTION = re.compile(
    r"\s*(?:pub(?:\([^)]*\))?\s+)?"
    r"(?:(?:default|const|async|unsafe|extern(?:\s+\"[^\"]*\")?)\s+)*"
    r"fn\s+(?P<name>\w+)\s*(?:<.*?>)?(?=\()"
)
# A string, or a character. Anything else after a single quote is a lifetime.
STRINGS = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\[^']*|[^'\\])'""")
TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\[^'\n]*|[^'\\\n])'|'?\w+|\n|\S""", re.DOTALL
)

RESULT = re.compile(r"->\s*(?P<type>.*?)\s*(?:\bwhere\b.*)?", re.DOTALL)
# What an emptied function returns, for types where that is easy to say.
EMPTY_VALUES = {
    re.compile(pattern): value
    for pattern, value in {
        r"\(\)": "()",
        r"[iu](?:8|16|32|64|128|size)": "0",
        r"f(?:32|64)": "0.0",
        r"bool": "false",
        r"String": "String::new()",
        r"&(?:'\w+\s+)?str": '""',
        r"Option<.*>": "None",
        r"Vec<.*>": "Vec::new()",
        r"(?:\w+::)*Result(?:<\(\)(?:,.*)?>)?": "Ok(())",
    }.items()
}

ATTRIBUTE = re.compile(r"\s*#!?\[")
TEST_ATTRIBUTE = re.compile(
    r"\s*#\[(?:cfg\((?:all\()?test\b|(?:\w+::)*test\b|test_case\b|rstest\b|bench\b)"
)

DECLARATION = re.compile(
    r"\b(?:fn|struct|enum|union|trait|type|const|static|mod)\s+(?:mut\s+)?"
    r"(?!(?:fn|unsafe|async|extern)\b)([A-Za-z_]\w*)"
)
PATTERNS = (
    re.compile(r"\blet\s+([^=;]*)="),
    re.compile(r"\bfor\s+(.*?)\s+in\b"),
    re.compile(r"\|([^|]*)\|"),
    re.compile(r"^\s*(.*?)=>"),
)
VARIABLE = re.compile(r"\b[a-z_]\w*\b(?!\s*(?:::|\())")
USE = re.compile(r"\s*(?:pub(?:\([^)]*\))?\s+)?use\s+(.*)")


def find_body(lines: list[str], line: int, column: int) -> tuple[int, int, str] | None:
    """Where the body opens after the parameters (line index and column), and what to put there.

    None if there is no body, as in a trait that only names the function.
    """
    signature = ""
    depth = 0
    for index in range(line, min(line + 30, len(lines))):
        text = STRINGS.sub(lambda match: " " * len(match[0]), lines[index]).split("//", 1)[0]
        for position in range(column, len(text)):
            char = text[position]
            depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(char, 0)
            if depth == 0 and char == ";":
                return None
            if depth == 0 and char == "{":
                return index, position, _stub(signature.strip())
            signature += char
        column = 0
    return None


def _stub(signature: str) -> str:
    """The compiler would warn about code after a plain `return`, and some crates forbid that."""
    match = RESULT.fullmatch(signature)
    if match is None:
        return " if true { return; }"
    for pattern, value in EMPTY_VALUES.items():
        if pattern.fullmatch(match["type"]):
            return f" if true {{ return {value}; }}"
    return " if true { unimplemented!() }"


def declared(line: str) -> set[str]:
    """The names that a line introduces, as far as the line alone shows them."""
    used = USE.match(line)
    if used:
        parts = re.split(r"[{},;]", used[1])
        names = {re.split(r"::|\bas\b", part)[-1].strip() for part in parts if part.strip()}
        return names - {"", "*", "self", "_"}
    found = set(DECLARATION.findall(line))
    for pattern in PATTERNS:
        for inner in pattern.findall(line):
            found |= set(VARIABLE.findall(inner.split(":", 1)[0] if "::" not in inner else inner))
    return found - {"mut", "ref", "_", "let", "if", "while", "else", "match"}


# --- Tests inside a source file ---


def test_lines(source: bytes) -> set[int]:
    """The numbers of the lines that belong to `#[test]` functions and `#[cfg(test)]` items."""
    lines = [line.decode(errors="replace") for line in split_lines(source)]
    found: set[int] = set()
    index = 0
    while index < len(lines):
        last = _end_of_test(lines, index) if TEST_ATTRIBUTE.match(lines[index]) else None
        if last is None:
            index += 1
            continue
        found.update(range(index + 1, last + 2))
        index = last + 1
    return found


def _end_of_test(lines: list[str], start: int) -> int | None:
    item = start + 1
    while item < len(lines) and (
        ATTRIBUTE.match(lines[item]) or lines[item].strip().startswith("//")
    ):
        item += 1
    for opened in range(item, min(item + 20, len(lines))):
        text = lines[opened].split("//", 1)[0].rstrip()
        if text.endswith((";", "}")):
            return opened
        if text.endswith("{"):
            indent = lines[item][: len(lines[item]) - len(lines[item].lstrip())]
            ends = range(opened + 1, len(lines))
            return next((n for n in ends if lines[n].startswith(f"{indent}}}")), None)
    return None


def without_tests(content: bytes, hunk: Hunk) -> Hunk | None:
    """Leave tests out of what gets undone. None if the hunk holds nothing else.

    A test that is undone together with the code that it checks cannot notice anything.
    """
    tests = test_lines(content)
    numbers = range(hunk.new_index + 1, hunk.new_end_index + 1)
    if hunk.new_lines:
        code = [n for n, line in zip(numbers, hunk.new_lines, strict=True)
                if line.strip() and n not in tests]  # fmt: skip
        if not code:
            return None
        if hunk.old_lines or not tests.intersection(numbers):
            return hunk
        end = next((n for n in range(code[0], numbers.stop) if n in tests), numbers.stop)
        kept = hunk.new_lines[code[0] - numbers.start : end - numbers.start]
        return Hunk(hunk.old_start, code[0], (), kept)
    inside = {hunk.new_index, hunk.new_index + 1} <= tests
    block = b"".join(hunk.old_lines)
    removed = test_lines(block)
    whole = all(n in removed for n, line in enumerate(hunk.old_lines, 1) if line.strip())
    return None if inside or whole else hunk
