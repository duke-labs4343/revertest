"""Parse zero-context git diffs into hunks that can be reverted one at a time."""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

HUNK_HEADER = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Hunk:
    """One changed region. Line numbers count from 1, as in the diff header."""

    old_start: int
    new_start: int
    old_lines: tuple[bytes, ...]
    new_lines: tuple[bytes, ...]

    @property
    def new_index(self) -> int:
        """Where the region begins in the new file, as an index into its list of lines.

        For a pure deletion git reports the line *before* the gap, so there is no "- 1".
        """
        return self.new_start - 1 if self.new_lines else self.new_start

    @property
    def new_end_index(self) -> int:
        return self.new_index + len(self.new_lines)

    @property
    def label(self) -> str:
        if not self.new_lines:
            return f"{max(self.new_start, 1)} (deleted lines)"
        last = self.new_start + len(self.new_lines) - 1
        return str(self.new_start) if last == self.new_start else f"{self.new_start}-{last}"

    def as_diff(self) -> str:
        """The change as diff lines. Long unchanged stretches inside it are shortened."""
        old = [_display(line) for line in self.old_lines]
        new = [_display(line) for line in self.new_lines]
        output = []
        matcher = SequenceMatcher(a=old, b=new, autojunk=False)
        for tag, old_from, old_to, new_from, new_to in matcher.get_opcodes():
            if tag == "equal":
                same = [f" {line}" for line in old[old_from:old_to]]
                output += same if len(same) <= 4 else [same[0], " ...", same[-1]]
            else:
                output += [f"-{line}" for line in old[old_from:old_to]]
                output += [f"+{line}" for line in new[new_from:new_to]]
        return "".join(f"{line}\n" for line in output)


def _display(line: bytes) -> str:
    return line.decode(errors="replace").rstrip("\r\n")


def split_lines(data: bytes) -> list[bytes]:
    """Split on \\n only, as git does. bytes.splitlines() would also split on a lone \\r."""
    lines = data.split(b"\n")
    tail = lines.pop()
    result = [line + b"\n" for line in lines]
    if tail:
        result.append(tail)
    return result


def parse_hunks(diff: bytes) -> list[Hunk]:
    hunks = []
    lines = split_lines(diff)
    i = 0
    while i < len(lines):
        header = HUNK_HEADER.match(lines[i])
        i += 1
        if not header:
            continue
        old_start, old_count, new_start, new_count = (
            1 if group is None else int(group) for group in header.groups()
        )
        # Count lines rather than look at prefixes: "--- x" may be a deleted "-- x".
        old: list[bytes] = []
        new: list[bytes] = []
        while i < len(lines) and (
            len(old) < old_count or len(new) < new_count or lines[i].startswith(b"\\")
        ):
            line = lines[i]
            i += 1
            if line.startswith(b"-"):
                old.append(line[1:])
            elif line.startswith(b"+"):
                new.append(line[1:])
            elif line.startswith(b"\\"):  # "\ No newline at end of file"
                side = new if new else old
                side[-1] = side[-1].removesuffix(b"\n")
        hunks.append(Hunk(old_start, new_start, tuple(old), tuple(new)))
    return hunks


def revert(content: bytes, hunk: Hunk) -> bytes:
    """Return `content` (the new version of the file) with one hunk undone."""
    lines = split_lines(content)
    if tuple(lines[hunk.new_index : hunk.new_end_index]) != hunk.new_lines:
        raise ValueError(f"hunk at line {hunk.new_start} does not match the file")
    before, after = lines[: hunk.new_index], lines[hunk.new_end_index :]
    old = list(hunk.old_lines)
    if after and old and not old[-1].endswith(b"\n"):
        old[-1] += b"\n"
    if old and before and not before[-1].endswith(b"\n"):
        before[-1] += b"\n"
    return b"".join(before + old + after)


def revert_all(content: bytes, hunks: list[Hunk]) -> bytes:
    """Undo several hunks of one file, from the bottom up so that line numbers stay valid."""
    for hunk in sorted(hunks, key=lambda hunk: hunk.new_index, reverse=True):
        content = revert(content, hunk)
    return content


def merge(content: bytes, first: Hunk, second: Hunk) -> Hunk:
    """Join two hunks of the same file, taking in the unchanged lines between them."""
    between = tuple(split_lines(content)[first.new_end_index : second.new_index])
    new_lines = first.new_lines + between + second.new_lines
    old_lines = first.old_lines + between + second.old_lines
    new_start = first.new_index + 1 if new_lines else first.new_start
    return Hunk(first.old_start, new_start, old_lines, new_lines)
