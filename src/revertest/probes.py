"""Turn a diff into probes: small, separate ways to undo part of a change.

There are four kinds:

- "revert" puts the old lines of one hunk back.
- "hollow" makes a function that the change added return at once. Deleting a whole new function
  only makes imports fail, which says nothing about whether a test checks it.
- "delete" removes a new file that cannot be hollowed. It can only show that nothing loads it.
- "group" undoes several parts at once, after the tests could not start without each one alone.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path, PurePosixPath

from revertest import brace_source, classify, python_source, rust_source
from revertest.diff import Hunk, parse_hunks, revert, revert_all, split_lines
from revertest.git import ChangedFile, changed_files, file_diff, git
from revertest.tangled import companions, join_until

Function = python_source.Function | brace_source.Function

PARTLY_PROBED = "only its functions are probed, not its other statements"
ONLY_REMOVES = "only removes definitions, and tests rarely check that something is gone"


@dataclass(frozen=True)
class Probe:
    path: str
    kind: str  # "revert", "hollow", "delete" or "group"
    label: str  # line numbers in the new version
    title: str
    diff: str  # the part of the change that this probe undoes
    content: bytes = field(repr=False)  # the file with that part undone
    hunks: tuple[Hunk, ...] = field(default=(), repr=False)  # what a "revert" undoes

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
        diff = file_diff(repo, base, head, file)
        hunks = parse_hunks(diff)
        if not hunks:
            is_binary = b"\nBinary files " in diff
            reason = "binary file" if is_binary else "same content, new name or permissions"
            plan.skipped.append(Skipped(file.path, reason))
            continue
        plan_file(plan, file, content, hunks)
    return plan


def plan_file(plan: Plan, file: ChangedFile, content: bytes, hunks: list[Hunk]) -> None:
    lang = brace_source.language(file.path)
    is_python = PurePosixPath(file.path).suffix == ".py"
    functions = python_source.functions(content) if is_python else []
    if is_python:
        if python_source.parse(content) is not None:
            hunks = join_until(_is_parseable, content, hunks)
    elif classify.uses_braces(file.path):
        hunks = join_until(partial(_is_balanced, lang), content, hunks)
    if lang == brace_source.RUST:
        hunks = _without_rust_tests(plan, file, content, hunks)
    seen = set()
    for hunk in hunks:
        if is_python:
            probes, reason = _probe_python(file, content, hunk, hunks, functions)
        elif classify.only_comments(file.path, [*hunk.old_lines, *hunk.new_lines]):
            probes, reason = [], "comments or blank lines"
        elif classify.uses_braces(file.path) and (
            brace_source.is_idle(content, hunk, file.path)
            or brace_source.same_code(content, hunk, file.path)
        ):
            probes, reason = [], "comments, layout or types"
        elif lang:
            probes, reason = _probe_braces(file, content, hunk, hunks, lang)
        elif classify.uses_braces(file.path) and not _is_balanced(lang, content, hunk):
            probes, reason = [], "cannot be undone on its own (brackets do not match)"
        else:
            probes, reason = [_revert_probe(file, content, hunk)], None
        # Two parts that depend on each other are undone together, whichever of them comes first.
        plan.probes.extend(probe for probe in probes if probe.content not in seen)
        seen |= {probe.content for probe in probes}
        if reason:
            plan.skipped.append(Skipped(f"{file.path}:{hunk.label}", reason))


def _without_rust_tests(
    plan: Plan, file: ChangedFile, content: bytes, hunks: list[Hunk]
) -> list[Hunk]:
    kept = []
    for hunk in hunks:
        code = rust_source.without_tests(content, hunk)
        if code:
            kept.append(code)
        else:
            plan.skipped.append(Skipped(f"{file.path}:{hunk.label}", "test code"))
    return kept


def _probe_python(
    file: ChangedFile,
    content: bytes,
    hunk: Hunk,
    hunks: list[Hunk],
    functions: list[python_source.Function],
) -> tuple[list[Probe], str | None]:
    """Return the probes for one hunk, and why part or all of it is not probed."""
    others = [other for other in hunks if other is not hunk]
    reverted = revert(content, hunk)
    if python_source.same_behaviour(reverted, content):
        return [], "comments, layout, docstrings or type hints"

    inside = [f for f in functions if _is_inside(f, hunk)]
    if any(line.strip() for line in hunk.old_lines):
        kept = {f.name for f in python_source.functions(reverted)}
        added = [f for f in inside if f.name not in kept]
        hollow = _hollow_python(file, content, added)
        hunk, complete = _without_new_functions(
            content, hunk, added, lambda line: not line.strip() or line.lstrip().startswith(b"#")
        )
        reason = None if complete else PARTLY_PROBED
        reverted = revert(content, hunk)
        if python_source.parse(reverted) is None:
            return hollow, "cannot be undone on its own (syntax error)"
        if python_source.same_behaviour(reverted, content):
            return hollow, reason
        if _only_removes_leftovers(content, reverted, hunk):
            return hollow, ONLY_REMOVES
        friends = _python_friends(content, hunk, others)
        return [*hollow, _revert_probe(file, content, hunk, friends)], reason

    block = b"".join(_dedent(hunk.new_lines))
    if inside:
        loose = python_source.has_loose_code(block)
        reason = PARTLY_PROBED if loose else None
        return _hollow_python(file, content, inside), reason
    if python_source.parse(reverted) is None:
        return [], "cannot be undone on its own (syntax error)"
    if python_source.only_definitions(block):
        return [], "new definitions without a function body to empty"
    return [_revert_probe(file, content, hunk, _python_friends(content, hunk, others))], None


def _probe_braces(
    file: ChangedFile, content: bytes, hunk: Hunk, hunks: list[Hunk], lang: str
) -> tuple[list[Probe], str | None]:
    """The same for Go, JavaScript, TypeScript and Rust."""
    others = [other for other in hunks if other is not hunk]
    old_block = b"".join(hunk.old_lines)
    before = {f.name for f in brace_source.functions(old_block, lang)}
    added: list[brace_source.Function] = []
    for function in brace_source.functions(content, lang):
        nested = added and function.last_line <= added[-1].last_line
        if _is_inside(function, hunk) and function.name not in before and not nested:
            added.append(function)
    probes = [
        _hollow_probe(file, content, function, brace_source.hollow(content, function))
        for function in added
    ]

    def is_comment(*lines: bytes) -> bool:
        return classify.only_comments(file.path, list(lines))

    def goes_along(line: bytes) -> bool:  # with a new function
        is_attribute = lang == brace_source.RUST and line.lstrip().startswith(b"#[")
        return is_attribute or is_comment(line)

    rest, complete = _without_new_functions(content, hunk, added, goes_along)
    reason = None if complete else PARTLY_PROBED
    if is_comment(*rest.old_lines, *rest.new_lines):
        return probes, reason
    if added and is_comment(*rest.old_lines) and all(map(goes_along, rest.new_lines)):
        return probes, reason
    if added and is_comment(*rest.old_lines):
        return probes, PARTLY_PROBED
    if is_comment(*rest.new_lines) and brace_source.only_functions(old_block, lang):
        return probes, ONLY_REMOVES
    if not _is_balanced(lang, content, rest):  # the end of an old function can close a new one
        rest, reason = hunk, None
    if not _is_balanced(lang, content, rest):
        return probes, "cannot be undone on its own (brackets do not match)"
    friends = companions(content, rest, others, brace_source.reader(lang))
    return [*probes, _revert_probe(file, content, rest, friends)], reason


def _without_new_functions(
    content: bytes, hunk: Hunk, added: Sequence[Function], ignorable: Callable[[bytes], bool]
) -> tuple[Hunk, bool]:
    """Leave functions that the hunk adds out of what gets undone.

    git joins a new function to an edit right next to it. Undoing both would only break the
    imports of whatever uses the function, and hide whether a test checks the edit. The second
    value is False if the hunk also holds other new lines, which are then left in place.
    """
    if not added:
        return hunk, True
    lines = split_lines(content)
    start = min(f.first_line for f in added) - 1
    end = max(f.last_line for f in added)
    before = lines[hunk.new_index : start]
    while before and ignorable(before[-1]):  # leave what is above the function too
        before.pop()
    after = lines[end : hunk.new_end_index]
    inside = {number for f in added for number in range(f.first_line - 1, f.last_line)}
    between = [lines[number] for number in range(start, end) if number not in inside]
    left_in_place = between + (after if before else [])
    complete = all(ignorable(line) for line in left_in_place)
    if before:
        return Hunk(hunk.old_start, hunk.new_start, hunk.old_lines, tuple(before)), complete
    return Hunk(hunk.old_start, end + 1 if after else end, hunk.old_lines, tuple(after)), complete


def _python_friends(content: bytes, hunk: Hunk, others: list[Hunk]) -> list[Hunk]:
    friends = companions(content, hunk, others, python_source.names)
    valid = python_source.parse(revert_all(content, [hunk, *friends])) is not None
    return friends if valid else []


def _is_parseable(content: bytes, hunk: Hunk) -> bool:
    return python_source.parse(revert(content, hunk)) is not None


def _is_balanced(lang: str | None, content: bytes, hunk: Hunk) -> bool:
    old, new = (brace_source.balance(lines, lang) for lines in (hunk.old_lines, hunk.new_lines))
    return old == new


def _only_removes_leftovers(content: bytes, reverted: bytes, hunk: Hunk) -> bool:
    if any(line.strip() for line in hunk.new_lines):
        return False
    block = b"".join(_dedent(hunk.old_lines))
    if python_source.only_definitions(block, imports=True):
        return True
    if python_source.in_class_body(reverted, hunk.new_index + 1):
        return False
    return python_source.only_leftovers(block, content)


def _is_inside(function: Function, hunk: Hunk) -> bool:
    return hunk.new_index < function.first_line and function.last_line <= hunk.new_end_index


def _dedent(lines: tuple[bytes, ...]) -> list[bytes]:
    indents = [len(line) - len(line.lstrip()) for line in lines if line.strip()]
    margin = min(indents, default=0)
    return [line[margin:] if line.strip() else line for line in lines]


def _hollow_python(
    file: ChangedFile, content: bytes, functions: list[python_source.Function]
) -> list[Probe]:
    hollowed = ((f, python_source.hollow(content, f)) for f in functions)
    return [_hollow_probe(file, content, f, data) for f, data in hollowed if data is not None]


def _hollow_probe(file: ChangedFile, content: bytes, function: Function, hollowed: bytes) -> Probe:
    body = split_lines(content)[function.first_line - 1 : function.last_line]
    return Probe(
        path=file.path,
        kind="hollow",
        label=f"{function.first_line}-{function.last_line}",
        title=f"empty the new function {function.name}()",
        diff=Hunk(0, function.first_line, (), tuple(body)).as_diff(),
        content=hollowed,
    )


def _revert_probe(
    file: ChangedFile, content: bytes, hunk: Hunk, friends: list[Hunk] | None = None
) -> Probe:
    if file.status == "A":
        kind, title = "delete", "remove the new file"
    elif not hunk.new_lines:
        kind, title = "revert", f"restore {_count(len(hunk.old_lines))}"
    elif not hunk.old_lines:
        kind, title = "revert", f"remove {_count(len(hunk.new_lines))}"
    else:
        kind, title = "revert", "put the old code back"
    if friends:
        title += f", together with the changes at {', '.join(f.label for f in friends)}"
    return _undo(file.path, kind, hunk.label, title, content, [hunk, *(friends or [])])


def group(content: bytes, probes: list[Probe]) -> Probe:
    """One probe that undoes everything these probes of one file undo."""
    hunks = {hunk for probe in probes for hunk in probe.hunks}
    # What is left of a hunk without its new functions can be here next to the whole hunk.
    whole = [hunk for hunk in hunks if not any(_is_part(hunk, other) for other in hunks)]
    label = ", ".join(probe.label for probe in probes)
    title = f"undo these {len(probes)} parts together, because none of them works alone"
    return _undo(probes[0].path, "group", label, title, content, whole)


def _is_part(hunk: Hunk, other: Hunk) -> bool:
    return (
        hunk != other
        and other.new_index <= hunk.new_index
        and hunk.new_end_index <= other.new_end_index
        and len(hunk.new_lines) < len(other.new_lines)
    )


def _undo(
    path: str, kind: str, label: str, title: str, content: bytes, hunks: list[Hunk]
) -> Probe:  # fmt: skip
    hunks = sorted(hunks, key=lambda hunk: hunk.new_index)
    diff = "".join(hunk.as_diff() for hunk in hunks)
    return Probe(path, kind, label, title, diff, revert_all(content, hunks), tuple(hunks))


def _count(lines: int) -> str:
    return f"{lines} line{'' if lines == 1 else 's'}"
