"""Turn a diff into probes: small, separate ways to undo part of a change.

There are three kinds:

- "revert" puts the old lines of one hunk back.
- "hollow" empties the body of a Python function that the change added. Deleting a whole new
  function only makes imports fail, which says nothing about whether a test checks it.
- "delete" removes a new file that cannot be hollowed. It can only show that nothing loads it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from revertest import classify, python_source
from revertest.diff import Hunk, merge, parse_hunks, revert, revert_all, split_lines
from revertest.git import ChangedFile, changed_files, file_diff, git


@dataclass(frozen=True)
class Probe:
    path: str
    kind: str  # "revert", "hollow" or "delete"
    label: str  # line numbers in the new version
    title: str
    diff: str  # the part of the change that this probe undoes
    content: bytes = field(repr=False)  # the file with that part undone

    @property
    def location(self) -> str:
        return f"{self.path}:{self.label}"


@dataclass(frozen=True)
class Skipped:
    location: str
    reason: str


@dataclass
class Plan:
    probes: list[Probe] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)


def build_plan(
    repo: Path, base: str, head: str, include: list[str] | None = None,
    exclude: list[str] | None = None,
) -> Plan:  # fmt: skip
    plan = Plan()
    for file in changed_files(repo, base, head):
        reason = classify.skip_reason(file.path, include or [], exclude or [])
        if file.status == "D":
            reason = reason or "deleted file"
        if not file.is_regular:
            reason = "symbolic link or submodule"
        if reason:
            plan.skipped.append(Skipped(file.path, reason))
            continue
        content = git(repo, "show", f"{head}:{file.path}")
        hunks = parse_hunks(file_diff(repo, base, head, file))
        plan_file(plan, file, content, hunks)
    return plan


def plan_file(plan: Plan, file: ChangedFile, content: bytes, hunks: list[Hunk]) -> None:
    is_python = PurePosixPath(file.path).suffix == ".py"
    functions = python_source.functions(content) if is_python else []
    if is_python:
        hunks = _keep_parseable(content, hunks)
    for hunk in hunks:
        if is_python:
            probes, reason = _probe_python(file, content, hunk, hunks, functions)
        elif classify.only_comments(file.path, [*hunk.old_lines, *hunk.new_lines]):
            probes, reason = [], "comments or blank lines"
        else:
            probes, reason = [_revert_probe(file, content, hunk)], None
        plan.probes.extend(probes)
        if reason:
            plan.skipped.append(Skipped(f"{file.path}:{hunk.label}", reason))


def _probe_python(
    file: ChangedFile,
    content: bytes,
    hunk: Hunk,
    hunks: list[Hunk],
    functions: list[python_source.Function],
) -> tuple[list[Probe], str | None]:
    """Return the probes for one hunk, and why part or all of it is not probed."""
    reverted = revert(content, hunk)
    if python_source.same_behaviour(reverted, content):
        return [], "comments, layout, docstrings or type hints"

    inside = [f for f in functions if _is_inside(f, hunk)]
    if _only_removes_definitions(hunk):
        return [], "only removes definitions, and tests rarely check that something is gone"
    if any(line.strip() for line in hunk.old_lines):
        kept = {f.name for f in python_source.functions(reverted)}
        added = [f for f in inside if f.name not in kept]
        hollow = _hollow_probes(file, content, added)
        hunk = _without_new_functions(content, hunk, added)
        reverted = revert(content, hunk)
        if python_source.parse(reverted) is None:
            return hollow, "cannot be undone on its own (syntax error)"
        if python_source.same_behaviour(reverted, content):
            return hollow, None
        return [*hollow, _revert_probe(file, content, hunk, _users(content, hunk, hunks))], None

    block = b"".join(_dedent(hunk.new_lines))
    if inside:
        loose = python_source.has_loose_code(block)
        reason = "only its functions are probed, not its other statements" if loose else None
        return _hollow_probes(file, content, inside), reason
    if python_source.parse(reverted) is None:
        return [], "cannot be undone on its own (syntax error)"
    if python_source.only_definitions(block):
        return [], "new definitions without a function body to empty"
    return [_revert_probe(file, content, hunk, _users(content, hunk, hunks))], None


def _without_new_functions(
    content: bytes, hunk: Hunk, added: list[python_source.Function]
) -> Hunk:  # fmt: skip
    """Leave functions that the hunk adds out of what gets undone.

    git joins a new function to an edit right next to it. Undoing both would only break the
    imports of whatever uses the function, and hide whether a test checks the edit.
    """
    if not added:
        return hunk
    lines = split_lines(content)
    start = min(f.first_line for f in added) - 1
    end = max(f.last_line for f in added)
    before = lines[hunk.new_index : start]
    while before and not before[-1].strip():  # leave the blank lines above the function too
        before.pop()
    if before:
        return Hunk(hunk.old_start, hunk.new_start, hunk.old_lines, tuple(before))
    after = tuple(lines[end : hunk.new_end_index])
    return Hunk(hunk.old_start, end + 1 if after else end, hunk.old_lines, after)


def _users(content: bytes, hunk: Hunk, hunks: list[Hunk]) -> list[Hunk]:
    """Other hunks that use a name which only `hunk` defines. They have to be undone with it."""
    users: list[Hunk] = []
    while True:
        names = python_source.dangling_names(content, revert_all(content, [hunk, *users]))
        lines = python_source.lines_using(content, names)
        more = [
            other
            for other in hunks
            if other.new_index != hunk.new_index
            and other not in users
            and any(other.new_index < line <= other.new_end_index for line in lines)
        ]
        if not more or python_source.parse(revert_all(content, [hunk, *users, *more])) is None:
            return users
        users += more


def _keep_parseable(content: bytes, hunks: list[Hunk]) -> list[Hunk]:
    """Join a hunk with the ones after it until undoing it leaves valid Python.

    One edited statement is often several hunks. Trying this costs no test runs.
    """
    if python_source.parse(content) is None:
        return hunks
    result = []
    i = 0
    while i < len(hunks):
        joined = hunks[i]
        step = 1
        while python_source.parse(revert(content, joined)) is None and i + step < len(hunks):
            joined = merge(content, joined, hunks[i + step])
            step += 1
        if python_source.parse(revert(content, joined)) is None:
            joined, step = hunks[i], 1
        result.append(joined)
        i += step
    return result


def _only_removes_definitions(hunk: Hunk) -> bool:
    if any(line.strip() for line in hunk.new_lines):
        return False
    return python_source.only_definitions(b"".join(_dedent(hunk.old_lines)), imports=True)


def _is_inside(function: python_source.Function, hunk: Hunk) -> bool:
    return hunk.new_index < function.first_line and function.last_line <= hunk.new_end_index


def _dedent(lines: tuple[bytes, ...]) -> list[bytes]:
    indents = [len(line) - len(line.lstrip()) for line in lines if line.strip()]
    margin = min(indents, default=0)
    return [line[margin:] if line.strip() else line for line in lines]


def _hollow_probes(
    file: ChangedFile, content: bytes, functions: list[python_source.Function]
) -> list[Probe]:
    lines = split_lines(content)
    probes = []
    for function in functions:
        hollowed = python_source.hollow(content, function)
        if hollowed is None:
            continue
        body = lines[function.first_line - 1 : function.last_line]
        probes.append(
            Probe(
                path=file.path,
                kind="hollow",
                label=f"{function.first_line}-{function.last_line}",
                title=f"empty the new function {function.name}()",
                diff=Hunk(0, function.first_line, (), tuple(body)).as_diff(),
                content=hollowed,
            )
        )
    return probes


def _revert_probe(
    file: ChangedFile, content: bytes, hunk: Hunk, users: list[Hunk] | None = None
) -> Probe:
    if file.status == "A":
        kind, title = "delete", "remove the new file"
    elif not hunk.new_lines:
        kind, title = "revert", f"restore {_count(len(hunk.old_lines))}"
    elif not hunk.old_lines:
        kind, title = "revert", f"remove {_count(len(hunk.new_lines))}"
    else:
        kind, title = "revert", "put the old code back"
    if users:
        title += f", together with its use at {', '.join(user.label for user in users)}"
    undone = [hunk, *(users or [])]
    diff = "".join(part.as_diff() for part in undone)
    return Probe(file.path, kind, hunk.label, title, diff, revert_all(content, undone))


def _count(lines: int) -> str:
    return f"{lines} line{'' if lines == 1 else 's'}"
