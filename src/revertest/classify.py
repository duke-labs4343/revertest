"""Decide which changed files are source code, and which are tests."""

from __future__ import annotations

from fnmatch import fnmatch
from pathlib import PurePosixPath

SLASH_COMMENTS = ("//", "/*", "*/", "* ")
HASH_COMMENTS = ("#",)

# Extension -> how a line that is only a comment starts.
SOURCE_EXTENSIONS: dict[str, tuple[str, ...]] = {
    ".py": HASH_COMMENTS,
    ".rb": HASH_COMMENTS,
    ".sh": HASH_COMMENTS,
    ".bash": HASH_COMMENTS,
    ".pl": HASH_COMMENTS,
    ".ex": HASH_COMMENTS,
    ".exs": HASH_COMMENTS,
    ".lua": ("--",),
    ".php": (*SLASH_COMMENTS, "#"),
    **dict.fromkeys(
        (
            ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte",
            ".go", ".rs", ".java", ".kt", ".scala", ".swift", ".dart", ".cs",
            ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".m", ".zig",
        ),
        SLASH_COMMENTS,
    ),
}  # fmt: skip

TEST_FOLDERS = {"test", "tests", "__tests__", "spec", "specs", "e2e"}
TEST_NAMES = (
    "test.*", "tests.*", "test_*.*", "*_test.*", "*.test.*", "*.spec.*", "*_spec.*",
    "*Test.java", "*Tests.java", "*Test.kt", "*Tests.cs", "*Test.php",
)  # fmt: skip


def has_test_name(path: str) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch(name, pattern) for pattern in TEST_NAMES)


def is_test(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        pure.name == "conftest.py"
        or has_test_name(path)
        or any(part in TEST_FOLDERS for part in pure.parts[:-1])
    )


def is_source(path: str) -> bool:
    return PurePosixPath(path).suffix in SOURCE_EXTENSIONS


def uses_braces(path: str) -> bool:
    return "//" in SOURCE_EXTENSIONS.get(PurePosixPath(path).suffix, ())


def only_comments(path: str, lines: list[bytes]) -> bool:
    prefixes = SOURCE_EXTENSIONS.get(PurePosixPath(path).suffix, ())
    texts = (line.decode(errors="replace").strip() for line in lines)
    return all(not text or (prefixes and text.startswith(prefixes)) for text in texts)


def skip_reason(path: str, include: list[str], exclude: list[str]) -> str | None:
    """Why a changed file is not probed, or None if it should be."""
    if any(fnmatch(path, pattern) for pattern in exclude):
        return "excluded"
    if any(fnmatch(path, pattern) for pattern in include):
        return None
    if is_test(path):
        return "test file"
    if not is_source(path):
        return "not source code"
    if path.endswith((".d.ts", ".d.mts", ".d.cts")):
        return "type declarations"
    if path.endswith((".min.js", ".min.mjs", ".min.cjs", ".pb.go", "_pb2.py", "_pb2_grpc.py")):
        return "generated file"
    return None
