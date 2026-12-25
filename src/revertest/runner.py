"""Run the test command against each probe, in worktrees that are thrown away afterwards."""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import groupby
from pathlib import Path

from revertest.git import GIT_LOCATION_VARS, worktree
from revertest.probes import Probe, group

NOTICED = "noticed"
UNNOTICED = "unnoticed"
NOT_LOADED = "not loaded"
INCONCLUSIVE = "inconclusive"

OUTPUT_LIMIT = 6000
# Never handed to the code under test, which may be somebody else's pull request.
SECRET_VARS = ("XAI_API_KEY",)
# Not valid in any language that revertest knows, so whatever loads the file must fail.
CANARY = b"(((( revertest canary: this file is broken on purpose\n"
# pytest: 1 means that tests ran and failed; 2 to 5 mean that they could not run at all.
PYTEST_DID_NOT_RUN = (2, 3, 4, 5)
# With pytest-xdist, -x ends in 2 as well. The last line then tells failed tests from errors.
XDIST_FOUND_A_FAILURE = re.compile(r"xdist.*stopping after \d+ failures.*\n.*\b\d+ failed\b")
# unittest reports a test module that cannot be imported as if it were a failing test.
UNITTEST_DID_NOT_RUN = "unittest.loader._FailedTest"
# go test names each package that does not compile, and carries on with the others.
GO_DID_NOT_BUILD = re.compile(r"^FAIL\s.*\[(build|setup) failed\]", re.MULTILINE)
GO_TEST_FAILED = re.compile(r"^\s*--- FAIL|^panic:", re.MULTILINE)
CARGO_DID_NOT_BUILD = re.compile(r"^error: could not compile ", re.MULTILINE)
# Node links ES modules before it runs any of them.
NODE_DID_NOT_LINK = " does not provide an export named "
# Node, esbuild (which vitest and tsx use) and Babel (Jest), about a file that does not parse.
JS_DID_NOT_PARSE = (
    r"{path}:\d+\n(?:.*\n){{0,6}}\W*SyntaxError: "
    r"|{path}:\d+:\d+: ERROR: "
    r"|SyntaxError: \S*{path}: "
)
SKIPPED = re.compile(r"\b(\d+) skipped\b|\bskipped=(\d+)")  # pytest, jest and others; unittest


class SetupError(RuntimeError):
    """The tests cannot be used to judge anything, such as when they already fail."""


@dataclass(frozen=True)
class RunResult:
    exit_code: int
    seconds: float
    output: str
    timed_out: bool = False

    @property
    def passed(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    @property
    def skipped_tests(self) -> int:
        """How many tests the last summary line says were skipped."""
        found = SKIPPED.findall(self.output)
        return int("".join(found[-1])) if found else 0


@dataclass(frozen=True)
class ProbeResult:
    probe: Probe
    verdict: str
    note: str = ""


@dataclass
class Settings:
    test_command: str
    setup_command: str | None = None
    links: list[str] = field(default_factory=list)
    timeout: float | None = None  # seconds; worked out from the baseline when None
    jobs: int = 1


def run_command(command: str, cwd: Path, timeout: float | None = None) -> RunResult:
    env = {k: v for k, v in os.environ.items() if k not in (*GIT_LOCATION_VARS, *SECRET_VARS)}
    # Python trusts a cached .pyc if the source has the same size and the same mtime in whole
    # seconds. Two probes a moment apart can match on both, and the second would test old code.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.monotonic()
    process = subprocess.Popen(
        command,
        shell=True,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    timed_out = False
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(process)
        output, _ = process.communicate()
    except BaseException:
        _kill_group(process)
        raise
    text = output.decode(errors="replace")[-OUTPUT_LIMIT:]
    return RunResult(process.returncode, time.monotonic() - started, text, timed_out)


def _kill_group(process: subprocess.Popen) -> None:
    """Kill the shell and everything it started."""
    if hasattr(os, "killpg"):
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    else:
        process.kill()


class Workspace:
    """One worktree with the full change checked out, and the test command to run in it."""

    def __init__(self, tree: Path, settings: Settings):
        self.tree = tree
        self.command = settings.test_command
        self.timeout = settings.timeout

    def run(self) -> RunResult:
        return run_command(self.command, self.tree, self.timeout)

    @contextmanager
    def replaced(self, path: str, content: bytes | None) -> Iterator[None]:
        """Swap a file's content for a while. None removes the file."""
        target = self.tree / path
        original, mode = target.read_bytes(), target.stat().st_mode
        try:
            if content is None:
                target.unlink()
            else:
                target.write_bytes(content)
            yield
        finally:
            target.write_bytes(original)
            target.chmod(mode)

    def without(self, probe: Probe):
        return self.replaced(probe.path, None if probe.kind == "delete" else probe.content)

    def could_not_run(self, result: RunResult, path: str) -> bool:
        """True if a failure says that the tests did not run, not that they noticed something.

        `path` is the file that was changed for this run.
        """
        uses_pytest = re.search(r"\bpytest\b", self.command) is not None
        if uses_pytest and result.exit_code in PYTEST_DID_NOT_RUN:
            return not XDIST_FOUND_A_FAILURE.search(result.output)
        if GO_DID_NOT_BUILD.search(result.output) and not GO_TEST_FAILED.search(result.output):
            return True
        if CARGO_DID_NOT_BUILD.search(result.output):
            return True
        if re.search(JS_DID_NOT_PARSE.format(path=re.escape(path)), result.output):
            return True
        return UNITTEST_DID_NOT_RUN in result.output or NODE_DID_NOT_LINK in result.output


@contextmanager
def open_workspace(repo: Path, commit: str, settings: Settings) -> Iterator[Workspace]:
    with worktree(repo, commit) as tree:
        for link in settings.links:
            source, target = repo / link, tree / link
            if not source.exists():
                raise SetupError(f"--link {link}: there is no such path in the repository")
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(source.resolve(), target_is_directory=source.is_dir())
        if settings.setup_command:
            result = run_command(settings.setup_command, tree)
            if not result.passed:
                raise SetupError(f"the setup command failed:\n{result.output}")
        yield Workspace(tree, settings)


def run_baseline(workspace: Workspace) -> RunResult:
    """The tests must pass with the full change, or a later failure means nothing."""
    result = workspace.run()
    if result.timed_out:
        raise SetupError("the tests did not finish within the timeout, before undoing anything")
    if not result.passed:
        raise SetupError(
            "the tests already fail with the full change in place, so there is nothing to compare "
            f"with (exit code {result.exit_code}). Last output:\n{result.output}"
        )
    if workspace.timeout is None:
        workspace.timeout = max(30.0, result.seconds * 4)
    return result


def judge(workspace: Workspace, probe: Probe) -> ProbeResult:
    with workspace.without(probe):
        result = workspace.run()
    if result.passed:
        verdict = NOT_LOADED if probe.kind == "delete" else UNNOTICED
        return ProbeResult(probe, verdict)
    if probe.kind == "delete":
        return ProbeResult(probe, INCONCLUSIVE, "the tests need this file, but may not check it")
    if result.timed_out:
        return ProbeResult(probe, NOTICED, "the tests ran into the timeout")
    if workspace.could_not_run(result, probe.path):
        return ProbeResult(probe, INCONCLUSIVE, "the tests could not start without it")
    return ProbeResult(probe, NOTICED)


def judge_file(
    workspace: Workspace, probes: list[Probe], report: Callable[[ProbeResult], None]
) -> list[ProbeResult]:
    """Judge the probes of one file. The first survivor triggers a check that the file is used."""
    results = []
    loaded: bool | None = None
    for probe in probes:
        if loaded is False:
            result = ProbeResult(probe, NOT_LOADED)
        else:
            result = judge(workspace, probe)
            if result.verdict == UNNOTICED and loaded is None:
                with workspace.replaced(probe.path, CANARY):
                    loaded = not workspace.run().passed
                if not loaded:
                    result = ProbeResult(probe, NOT_LOADED)
        report(result)
        results.append(result)
    return _judge_together(workspace, results, report)


def _judge_together(
    workspace: Workspace, results: list[ProbeResult], report: Callable[[ProbeResult], None]
) -> list[ProbeResult]:
    """Try the parts that stop the tests from running as one. Often they only compile together."""
    stuck = [r for r in results if r.verdict == INCONCLUSIVE and r.probe.kind == "revert"]
    if len(stuck) < 2:
        return results
    content = (workspace.tree / stuck[0].probe.path).read_bytes()
    result = judge(workspace, group(content, [r.probe for r in stuck]))
    if result.verdict == INCONCLUSIVE:
        return results
    report(result)
    return [*(r for r in results if r not in stuck), result]


def check(
    repo: Path,
    commit: str,
    probes: list[Probe],
    settings: Settings,
    report: Callable[[ProbeResult], None] = lambda result: None,
    on_baseline: Callable[[RunResult], None] = lambda result: None,
) -> list[ProbeResult]:
    """Judge every probe. Files are shared out over `settings.jobs` worktrees."""
    by_file = [list(group) for _, group in groupby(probes, key=lambda probe: probe.path)]
    with open_workspace(repo, commit, settings) as first, contextlib.ExitStack() as stack:
        on_baseline(run_baseline(first))
        spaces = [first]
        for _ in range(min(settings.jobs, len(by_file)) - 1):
            extra = stack.enter_context(open_workspace(repo, commit, settings))
            extra.timeout = first.timeout
            spaces.append(extra)

        def work(files: list[Probe]) -> list[ProbeResult]:
            space = spaces.pop()  # there are never more threads than worktrees
            try:
                return judge_file(space, files, report)
            finally:
                spaces.append(space)

        if len(spaces) == 1:
            return [result for files in by_file for result in work(files)]
        with ThreadPoolExecutor(len(spaces)) as pool:
            try:
                return [result for results in pool.map(work, by_file) for result in results]
            except BaseException:  # Ctrl-C too: do not start the files that are still waiting
                pool.shutdown(wait=False, cancel_futures=True)
                raise
