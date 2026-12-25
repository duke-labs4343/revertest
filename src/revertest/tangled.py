"""Find the parts of a change that only make sense together.

git splits a change by where it is, not by what belongs together. Undoing one part alone can leave
a bracket open or a name undefined, and then the tests fail for a reason that says nothing about
what they check.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property, lru_cache

from revertest.diff import Hunk, merge, revert, revert_all


@dataclass(frozen=True)
class Names:
    """The names that a file defines, and the lines where it uses names.

    What belongs to one function is written as "function:name". A name that is used there can be
    defined there, or outside as just "name".
    """

    bound: frozenset[str]
    used: dict[str, list[int]]
    unused: frozenset[str] = frozenset()  # only what the language refuses to compile, as Go does

    def defines(self, name: str) -> bool:
        return name in self.bound or name.rpartition(":")[2] in self.bound

    @cached_property
    def undefined(self) -> set[str]:
        """Includes what the language itself defines, and what comes from other files."""
        return {name for name in self.used if not self.defines(name)}


def join_until(
    valid: Callable[[bytes, Hunk], bool], content: bytes, hunks: list[Hunk]
) -> list[Hunk]:
    """Join a hunk with the ones after it until undoing it is valid. This runs no tests.

    One edited statement is often several hunks. A hunk that nothing helps is left as it was.
    """
    result = []
    i = 0
    while i < len(hunks):
        joined = hunks[i]
        step = 1
        while not valid(content, joined) and i + step < len(hunks):
            joined = merge(content, joined, hunks[i + step])
            step += 1
        if not valid(content, joined):
            joined, step = hunks[i], 1
        result.append(joined)
        i += step
    return result


def companions(
    content: bytes, hunk: Hunk, others: list[Hunk], names: Callable[[bytes], Names]
) -> list[Hunk]:
    """Other hunks that have to be undone together with this one.

    They use a name that is only defined here, or define a name that the old code here needs.
    """
    found: list[Hunk] = []
    new = names(content)
    known = new.bound | names(revert_all(content, [hunk, *others])).bound
    while True:
        old = names(revert_all(content, [hunk, *found]))
        # A variable can lose its definition and then hit something else with the same name.
        lost = (old.used.keys() & known) - old.bound
        broken = lost | (old.undefined - new.undefined)
        lines = {_in_new_file(line, [hunk, *found]) for name in broken for line in old.used[name]}
        unused = old.unused - new.unused
        more = []
        for other in others:
            if other in found:
                continue
            needed = any(other.new_index < line <= other.new_end_index for line in lines if line)
            if not needed and (broken or unused):
                back, gone = _effect(content, other, names)
                needed = bool(unused & gone)
                needed |= any(name in back or name.rpartition(":")[2] in back for name in broken)
            if needed:
                more.append(other)
        if not more:
            return found
        found += more


@lru_cache(maxsize=1024)
def _effect(
    content: bytes, hunk: Hunk, names: Callable[[bytes], Names]
) -> tuple[frozenset[str], frozenset[str]]:
    """The names that undoing one hunk brings back, and those that it takes away."""
    now, then = names(content).bound, names(revert(content, hunk)).bound
    return then - now, now - then


def _in_new_file(line: int, undone: list[Hunk]) -> int | None:
    """Where a line of the undone version is in the new file. None if it was put back."""
    shift = 0
    for hunk in sorted(undone, key=lambda hunk: hunk.new_index):
        start = hunk.new_index - shift
        if line <= start:
            break
        if line <= start + len(hunk.old_lines):
            return None
        shift += len(hunk.new_lines) - len(hunk.old_lines)
    return line + shift
