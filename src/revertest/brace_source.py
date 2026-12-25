"""What revertest can work out about Go, JavaScript, TypeScript and Rust files.

This is not a parser. It goes by the layout that gofmt, prettier, rustfmt and others produce: the
line that ends a function's signature opens its body, and the closing brace is indented like the
line the function starts on. A function with another layout is not found, and is then treated like
any other code.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import PurePosixPath

from revertest import rust_source
from revertest.diff import Hunk, revert, split_lines
from revertest.tangled import Names

GO = "go"
JAVASCRIPT = "js"
TYPESCRIPT = "ts"
RUST = "rust"
LANGUAGES = {
    ".go": GO,
    ".rs": RUST,
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs"), JAVASCRIPT),
    **dict.fromkeys((".ts", ".tsx", ".mts", ".cts"), TYPESCRIPT),
}
# The rest of the body stays in place behind this. Go would otherwise refuse to compile the file,
# because of the imports and variables that are no longer used.
STUBS = {GO: " return;", JAVASCRIPT: " return;", TYPESCRIPT: " return undefined as any;"}

GO_FUNCTION = re.compile(
    r"func\s+(?:\(\s*(?:\w+\s+)?\*?(?P<owner>\w+)[^()]*\)\s*)?(?P<name>\w+)\s*(?:\[[^\]]*\])?(?=\()"
)
_GENERIC = r"\s*(?:<[^()]*>)?\s*"
JS_FUNCTIONS = [
    # function f(        export default async function f(
    re.compile(rf"\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\b\s*\*?\s*(?P<name>\w+){_GENERIC}(?=\()"),
    # const f = (        exports.f = async function (        f: function (        f = (
    re.compile(
        r"\s*(?:export\s+)?(?:const\s+|let\s+|var\s+|static\s+|(?:public|private|protected|readonly)\s+)*"
        rf"(?P<name>[\w$.]+)\s*[=:]\s*(?:async\s+)?(?:function\b\s*\*?\s*\w*)?{_GENERIC}(?=\()"
    ),
    # f(        static async f(        get f(
    re.compile(
        r"\s*(?:(?:public|private|protected|static|async|override|get|set)\s+)*\*?\s*"
        rf"(?P<name>[#\w$]+){_GENERIC}(?=\()"
    ),
]  # fmt: skip
NOT_A_METHOD = {
    "if", "for", "while", "switch", "catch", "with", "function", "return", "await", "async",
    "constructor",
}  # fmt: skip
# const f = x => {
JS_BARE_ARROW = re.compile(
    r"\s*(?:export\s+)?(?:const|let|var)\s+(?P<name>[\w$]+)\s*=\s*(?:async\s+)?[\w$]+(?=\s*=>)"
)
# A brace right after the colon opens a type. One after a bracket opens a value.
JS_BODY = re.compile(
    r"(?P<head>\s*(?::\s*[^\s{][^{]*?)?\s*(?:=>\s*)?(?<![(\[,=]))\{(?P<body>.*)", re.DOTALL
)
GO_TYPE_WORDS = {"chan", "func", "map", "struct", "interface"}

COMMENT_LINE = re.compile(r"\s*(//|/\*|\*/|\* |\*$)")
# Quotes that open and close on the same line. What is inside does not name or nest anything.
STRINGS = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""")
GO_RAW_STRING = re.compile(r"`[^`]*`")


@dataclass(frozen=True)
class Function:
    name: str
    first_line: int
    last_line: int
    signature: str
    body_line: int  # the line that opens the body
    stub_line: str  # that line, with a return as the first thing in the body


def language(path: str) -> str | None:
    return LANGUAGES.get(PurePosixPath(path).suffix)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


# --- Functions ---


@lru_cache(maxsize=8)
def functions(source: bytes, lang: str) -> tuple[Function, ...]:
    """Every function whose body does something, nested ones too."""
    lines = [_decode(line) for line in split_lines(source)]
    found = (_function_at(lines, index, lang) for index in range(len(lines)))
    return tuple(function for function in found if function)


def hollow(source: bytes, function: Function) -> bytes:
    """The whole file with this function returning before it does anything."""
    lines = split_lines(source)
    lines[function.body_line - 1] = function.stub_line.encode("utf-8", "surrogateescape")
    return b"".join(lines)


def _function_at(lines: list[str], start: int, lang: str) -> Function | None:
    match = _match_start(lines[start], lang)
    if match is None:
        return None
    bare = match.re is JS_BARE_ARROW
    close = (start, match.end()) if bare else _closing_paren(lines, start, match.end(), lang)
    if close is None:
        return None
    end, column = close
    line = lines[end]
    opened, before = end, line[:column]
    if lang == RUST:
        place = rust_source.find_body(lines, end, column)
        if place is None:
            return None
        opened, brace, stub = place
        before, head, body = "", lines[opened][:brace], lines[opened][brace + 1 :]
    else:
        split = _split_go(line[column:]) if lang == GO else _split_js(line[column:])
        if split is None:
            return None
        head, body = split
        stub = STUBS[lang]
    if body.strip():
        if body.strip().startswith("}") or not body.rstrip().rstrip(",;)").endswith("}"):
            return None
        last = opened
    else:
        last = _closing_brace(lines, start, opened)
        if last is None or all(_is_comment(text) for text in lines[opened + 1 : last]):
            return None
    groups = match.groupdict()
    name = f"{groups['owner']}.{groups['name']}" if groups.get("owner") else groups["name"]
    first_column = match.start("name")
    signature = "".join([*lines[start:end], line[:column]])[first_column:]
    stub_line = f"{before}{head}{{{stub}{body}"
    return Function(name, start + 1, last + 1, signature, opened + 1, stub_line)


def _match_start(line: str, lang: str) -> re.Match | None:
    if lang == GO:
        return GO_FUNCTION.match(line)
    if lang == RUST:
        return rust_source.FUNCTION.match(line)
    for pattern in (JS_BARE_ARROW, *JS_FUNCTIONS):
        match = pattern.match(line)
        if match and match["name"] not in NOT_A_METHOD:
            return match
    return None


def _closing_paren(lines: list[str], start: int, column: int, lang: str) -> tuple[int, int] | None:
    """Where the parenthesis that opens at `column` is closed: line index, and column after it."""
    depth = 0
    for index in range(start, min(start + 40, len(lines))):
        text = _without_strings(lines[index], lang)
        for position in range(column, len(text)):
            depth += {"(": 1, ")": -1}.get(text[position], 0)
            if depth == 0:
                return index, position + 1
        column = 0
    return None


def _closing_brace(lines: list[str], start: int, opened: int) -> int | None:
    indent = lines[start][: len(lines[start]) - len(lines[start].lstrip())]
    for index in range(opened + 1, len(lines)):
        if lines[index].startswith(f"{indent}}}"):
            return index
    return None


def _split_js(rest: str) -> tuple[str, str] | None:
    match = JS_BODY.fullmatch(rest)
    return (match["head"], match["body"]) if match else None


def _split_go(rest: str) -> tuple[str, str] | None:
    """The results with names, so that a bare `return` is allowed, and what follows the brace."""
    depth = 0
    for position, char in enumerate(rest):
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(char, 0)
        before = rest[:position].rstrip()
        if char == "{" and depth == 0 and not before.endswith(("struct", "interface")):
            return _named_results(before.strip()), rest[position + 1 :]
        if char == "{":
            depth += 1
        if char == "}":
            depth -= 1
    return None


def _named_results(results: str) -> str:
    if not results:
        return " "
    if not results.startswith("("):
        return f" (_ {results}) "
    parts = _split_commas(results[1:-1])
    words = [re.match(r"(\w+)\s+\S", part) for part in parts]
    if any(word and word[1] not in GO_TYPE_WORDS for word in words):
        return f" {results} "
    return f" ({', '.join(f'_ {part}' for part in parts)}) "


def _split_commas(text: str) -> list[str]:
    parts, depth = [""], 0
    for char in text:
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append("")
        else:
            parts[-1] += char
    return [part.strip() for part in parts if part.strip()]


def _is_comment(text: str) -> bool:
    return not text.strip() or COMMENT_LINE.match(text) is not None


def _without_strings(line: str, lang: str | None) -> str:
    """The line with quoted text blanked out, at the same columns, and without a comment."""
    if COMMENT_LINE.match(line):
        return ""
    strings = rust_source.STRINGS if lang == RUST else STRINGS
    line = strings.sub(lambda match: " " * len(match[0]), line)
    return line.split("//", 1)[0]


def only_functions(block: bytes, lang: str) -> bool:
    """True if a block holds nothing but whole functions and comments."""
    lines = [_decode(line) for line in split_lines(block)]
    inside = {n for f in functions(block, lang) for n in range(f.first_line, f.last_line + 1)}
    return bool(inside) and all(
        number in inside or _is_comment(line) for number, line in enumerate(lines, 1)
    )


# --- Comments, types and layout ---

# Only one that has its lines to itself. In the middle of a line, "/*" can be part of a pattern.
LONG_COMMENT = re.compile(rb"^[ \t]*/\*(?:(?!\*/).)*\*/[ \t\r]*$", re.DOTALL | re.MULTILINE)
# A statement about types in TypeScript, with the lines below it that are indented or close it.
TYPES = re.compile(
    rb"^(?:export[ ]+)?(?:declare[ ]+)?(?:interface[ ]+\w|type[ ]+[\w{]|import[ ]+type[ ]+[\w{*]).*"
    rb"(?:\n(?:[ \t}|&)\]>].*)?$)*",
    re.MULTILINE,
)


@lru_cache(maxsize=8)
def _idle_lines(source: bytes, lang: str | None) -> frozenset[int]:
    found: set[int] = set()
    for pattern in (LONG_COMMENT, TYPES) if lang == TYPESCRIPT else (LONG_COMMENT,):
        for match in pattern.finditer(source):
            first = source.count(b"\n", 0, match.start()) + 1
            found.update(range(first, first + match[0].count(b"\n") + 1))
    return frozenset(found)


def is_idle(content: bytes, hunk: Hunk, path: str) -> bool:
    """True if a change stays inside comments and types, both before and after it."""
    lang = language(path)

    def idle(source: bytes, lines: tuple[bytes, ...]) -> bool:
        known = _idle_lines(source, lang)
        numbered = enumerate(lines, hunk.new_index + 1)
        return all(
            number in known or not line.strip() or line.lstrip().startswith(b"//")
            for number, line in numbered
        )

    return idle(content, hunk.new_lines) and idle(revert(content, hunk), hunk.old_lines)


TOKEN = re.compile(
    r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|[\w$]+|\n|\S""",
    re.DOTALL,
)
# JavaScript ends a statement at a line break after these.
STOPS_AT_LINE_END = {"return", "throw", "break", "continue", "yield", "async"}
TYPE_STATEMENT = re.compile(
    r"""^\s*(?:import|export)\s+type\b[^;'"]*(?:['"][^'"\n]*['"])?;?$"""
    r"""|^\s*(?:export\s+)?type\s+\w+[^;{]*;$""",
    re.MULTILINE,
)


def same_code(content: bytes, hunk: Hunk, path: str) -> bool:
    """True if a change only moves code around on its lines, or only touches comments."""
    lang = language(path)
    lines = (*hunk.old_lines, *hunk.new_lines)
    if lang is None and any(line.lstrip().startswith(b"#") for line in lines):
        return False  # a line break ends a C preprocessor directive
    # Spaces matter inside a string.
    above = b"".join(split_lines(content)[: hunk.new_index])
    if lang == RUST:
        if '"' in rust_source.TOKEN.findall(_decode(above)):
            return False
    elif above.count(b"`") % 2 or above.count(b'"""') % 2:
        return False
    return _tokens(hunk.old_lines, lang) == _tokens(hunk.new_lines, lang)


def _tokens(lines: tuple[bytes, ...], lang: str | None) -> list[str]:
    text = _decode(b"".join(lines))
    if lang == TYPESCRIPT:
        text = TYPE_STATEMENT.sub("", text)
    tokens: list[str] = []
    for token in (rust_source.TOKEN if lang == RUST else TOKEN).findall(text):
        if token.startswith(("//", "/*")):
            continue
        if token == "\n" and not (tokens and tokens[-1] in STOPS_AT_LINE_END):
            continue
        if lang and token in ")]}" and tokens and tokens[-1] == ",":
            tokens.pop()
        if token[0] == token[-1] == "'" and lang in (JAVASCRIPT, TYPESCRIPT) and '"' not in token:
            token = f'"{token[1:-1]}"'
        tokens.append(token)
    return tokens


# --- Brackets ---


def balance(lines: tuple[bytes, ...], lang: str | None = None) -> tuple[int, int, int]:
    """How many brackets of each kind these lines leave open."""
    text = "".join(_without_strings(_decode(line), lang) for line in lines)
    return tuple(text.count(a) - text.count(b) for a, b in ("()", "[]", "{}"))  # type: ignore


# --- Names ---

IDENTIFIER = re.compile(r"(?P<dot>(?<!\.)\.\s*)?(?P<name>[A-Za-z_$][\w$]*)")
JS_DECLARATION = re.compile(r"\b(?:const|let|var|class|function)\b\s*\*?\s*([A-Za-z_$][\w$]*)")
JS_UNPACKED = re.compile(r"\b(?:const|let|var|import)\b[^={(]*[{\[]([^}\]]*)[}\]]")
JS_IMPORT = re.compile(r"\s*import\s+(?:\*\s+as\s+)?([A-Za-z_$][\w$]*)")
GO_IMPORT = re.compile(r'\s*(?:import\s+)?(?:(?P<alias>[\w.]+)\s+)?"(?P<path>[^"\s]+)"\s*$')
GO_SHORT = re.compile(r"(?:^|\b(?:if|for|switch|case)\b)\s*((?:\w+\s*,\s*)*\w+)\s*:=")
GO_DECLARATION = re.compile(r"\b(?:var|const|type|func)\s+(?:\([^()]*\)\s*)?((?:\w+\s*,\s*)*\w+)")
GO_FIELD = re.compile(r"\s+((?:\w+\s*,\s*)*\w+)\s+(?:[\w*]|\[|\(|<-)")
GO_ASSIGNED = re.compile(r"\s*((?:\w+\s*,\s*)*\w+)\s*=(?!=)")
GO_KEYWORDS = {
    "return", "go", "defer", "case", "goto", "range", "if", "for", "switch", "select", "else",
    "var", "const", "type", "func", "import", "package", "break", "continue", "default",
}  # fmt: skip


@dataclass
class _Line:
    declares: set[str]
    must_use: set[str]  # Go refuses to compile unused imports and variables
    mentions: list[tuple[str, bool]]  # name, and whether it is only given a value here
    members: list[str]  # names after a dot


@lru_cache
def reader(lang: str) -> Callable[[bytes], Names]:
    """`names` for one language. Always the same object, so that results can be cached by it."""
    return partial(names, lang=lang)


@lru_cache(maxsize=64)
def names(source: bytes, lang: str) -> Names:
    lines = [_decode(line) for line in split_lines(source)]
    bound: set[str] = set()
    must_use: set[str] = set()
    read: set[str] = set()
    used: dict[str, list[int]] = {}
    for scope, first, last, signature in _regions(source, lang, len(lines)):
        found = [_read_line(line, lang, scope != "") for line in lines[first - 1 : last]]
        local = {match["name"] for match in IDENTIFIER.finditer(signature)}
        local = local.union(*(line.declares for line in found))
        bound |= {_scoped(scope, name) for name in local}
        must_use |= {_scoped(scope, name) for line in found for name in line.must_use}
        for number, line in enumerate(found, first):
            for name, only_assigned in line.mentions:
                used.setdefault(_scoped(scope, name), []).append(number)
                if not only_assigned:
                    read.add(_scoped(scope, name) if name in local else name)
            for name in line.members:
                used.setdefault(name, []).append(number)
    return Names(frozenset(bound), used, frozenset(must_use - read))


def _scoped(scope: str, name: str) -> str:
    return f"{scope}:{name}" if scope else name


def _regions(source: bytes, lang: str, count: int) -> Iterator[tuple[str, int, int, str]]:
    """Outermost functions, and the lines between them: scope, first line, last line, signature."""
    next_line = 1
    for function in functions(source, lang):
        if function.first_line < next_line:
            continue
        # The line with the signature belongs outside, since that is where the name is known.
        yield "", next_line, function.first_line, ""
        yield function.name, function.first_line + 1, function.last_line, function.signature
        next_line = function.last_line + 1
    yield "", next_line, count, ""


@lru_cache(maxsize=16384)
def _read_line(line: str, lang: str, inside: bool) -> _Line:
    if lang == GO:
        return _read_go(line, inside)
    return _read_rust(line) if lang == RUST else _read_js(line)


def _read_rust(line: str) -> _Line:
    text = _without_strings(line, RUST)
    declared = rust_source.declared(text)
    mentions, _ = _mentions(text, declared, set())
    return _Line(declared, set(), mentions, [])


def _read_go(line: str, inside: bool) -> _Line:
    imported = None if inside else GO_IMPORT.match(line)
    if imported:
        name = {imported["alias"] or _package_name(imported["path"])} - {"_", "."}
        return _Line(name, name, [], [])
    text = _without_strings(GO_RAW_STRING.sub('""', line), GO)
    declared = set()
    for pattern in (GO_SHORT, GO_DECLARATION):
        for match in pattern.finditer(text):
            declared |= _listed(match[1])
    declared.discard("_")
    must_use = set(declared) if inside else set()
    field = GO_FIELD.match(text)
    if field and not inside and not _listed(field[1]) & GO_KEYWORDS:
        declared |= _listed(field[1])
    plain = GO_ASSIGNED.match(text)
    mentions, members = _mentions(text, declared, _listed(plain[1]) if plain else set())
    return _Line(declared, must_use, mentions, members)


def _read_js(line: str) -> _Line:
    text = _without_strings(line, JAVASCRIPT)
    declared = set(JS_DECLARATION.findall(text)) | set(JS_IMPORT.findall(text))
    for inner in JS_UNPACKED.findall(text):
        parts = (re.split(r"\s+as\s+|:", part)[-1] for part in inner.split(","))
        declared |= {part.split("=")[0].strip(" .") for part in parts} - {""}
    mentions, _ = _mentions(text, declared, set())
    return _Line(declared, set(), mentions, [])


def _mentions(
    text: str, declared: set[str], assigned: set[str]
) -> tuple[list[tuple[str, bool]], list[str]]:
    """Names that a line uses, and those after a dot. Declaring a name is not a use of it."""
    mentions, members = [], []
    seen = set()
    for match in IDENTIFIER.finditer(text):
        name = match["name"]
        if match["dot"]:
            members.append(name)
            continue
        first = name not in seen
        seen.add(name)
        if not (first and name in declared):
            mentions.append((name, first and name in assigned))
    return mentions, members


def _listed(names: str) -> set[str]:
    return {name.strip() for name in names.split(",")}


def _package_name(path: str) -> str:
    parts = path.split("/")
    if len(parts) > 1 and re.fullmatch(r"v\d+", parts[-1]):
        parts.pop()
    return re.sub(r"\.v\d+$", "", parts[-1]).removeprefix("go-")
