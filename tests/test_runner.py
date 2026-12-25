import sys
import time
from pathlib import Path

import pytest

from revertest.git import worktree
from revertest.probes import build_plan
from revertest.runner import RunResult, Settings, SetupError, Workspace, check, run_command

PYTHON = f'"{sys.executable}"'

BEFORE = "def add(a, b):\n    return a + b\n\n\ndef size(n):\n    return n\n"
AFTER = "def add(a, b):\n    return b + a + 0\n\n\ndef size(n):\n    return n * 1024\n"
TEST = """\
import unittest
import m


class T(unittest.TestCase):
    def test(self):
        {}
"""


def verdicts(repo, before, after, settings):
    base = repo.commit(before)
    head = repo.commit(after)
    plan = build_plan(repo.path, base, head)
    results = check(repo.path, head, plan.probes, settings)
    return {result.probe.location: result.verdict for result in results}


@pytest.mark.parametrize("jobs", [1, 3])
def test_verdicts(repo, unittest_settings, jobs):
    unittest_settings.jobs = jobs
    before = {"m.py": BEFORE, "unused.py": "a = 1\nb = 1\nc = 1\n"}
    after = {
        "m.py": AFTER,
        "unused.py": "a = 2\nb = 1\nc = 2\n",
        "test_m.py": TEST.format("self.assertEqual(m.size(1), 1024); m.add(1, 2)"),
    }
    assert verdicts(repo, before, after, unittest_settings) == {
        "m.py:2": "unnoticed",
        "m.py:6": "noticed",
        "unused.py:1": "not loaded",
        "unused.py:3": "not loaded",
    }


def test_checkout_is_left_alone(repo, unittest_settings):
    before = {"m.py": BEFORE, "test_m.py": TEST.format("m.size(1)")}
    repo.commit(before)
    repo.commit({"m.py": AFTER})
    repo.write({"m.py": "work in progress\n", "untracked.txt": "mine\n"})
    head = repo.git("rev-parse", "HEAD")
    plan = build_plan(repo.path, "HEAD~1", "HEAD")
    check(repo.path, "HEAD", plan.probes, unittest_settings)
    assert (repo.path / "m.py").read_text() == "work in progress\n"
    assert repo.git("status", "--porcelain") == "M m.py\n?? untracked.txt"
    assert repo.git("rev-parse", "HEAD") == head
    assert len(repo.git("worktree", "list").splitlines()) == 1


def test_failing_tests_stop_the_run(repo, unittest_settings):
    broken = {"m.py": AFTER, "test_m.py": TEST.format("self.fail('no')")}
    with pytest.raises(SetupError, match="already fail"):
        verdicts(repo, {"m.py": BEFORE}, broken, unittest_settings)


@pytest.mark.parametrize("command", [f"{PYTHON} -m unittest", f"{PYTHON} -m pytest -q"])
def test_tests_that_cannot_start_prove_nothing(repo, command):
    before = {"m.py": "x = 1\n"}
    after = {
        "m.py": "x = 1\nLIMIT = 5\n",
        "test_m.py": TEST.replace("import m\n", "from m import LIMIT\n").format("pass"),
    }
    assert verdicts(repo, before, after, Settings(command)) == {"m.py:2": "inconclusive"}


def test_removing_a_new_file_only_shows_whether_it_is_needed(repo):
    command = f"{PYTHON} -c \"open('used.js')\""
    after = {"used.js": "a();\n", "unused.js": "b();\n"}
    assert verdicts(repo, {"x": ""}, after, Settings(command)) == {
        "used.js:1": "inconclusive",
        "unused.js:1": "not loaded",
    }


def test_hanging_tests_count_as_noticed(repo):
    before = {"m.py": "import time\ntime.sleep(60)\n"}  # not endless, in case it is left behind
    after = {"m.py": "import time\ntime.sleep(0)\n"}
    settings = Settings(f"{PYTHON} m.py", timeout=2)
    assert verdicts(repo, before, after, settings) == {"m.py:2": "noticed"}


def test_same_size_edits_are_not_hidden_by_cached_bytecode(repo, unittest_settings):
    names = [f"f{i}" for i in range(6)]
    before = {"m.py": "\n\n\n".join(f"def {n}():\n    return 1" for n in names) + "\n"}
    checks = "; ".join(f"self.assertEqual(m.{n}(), 2)" for n in names)
    after = {
        "m.py": before["m.py"].replace("return 1", "return 2"),
        "test_m.py": TEST.format(checks),
    }
    assert set(verdicts(repo, before, after, unittest_settings).values()) == {"noticed"}


def test_setup_and_links_reach_the_temporary_checkout(repo):
    repo.commit({"m.py": "x = 1\n", ".gitignore": "deps\n"})
    repo.commit({"m.py": "x = 2\n"})
    repo.write({"deps/lib.txt": "x"})
    settings = Settings(
        test_command=f"{PYTHON} -c \"open('deps/lib.txt'); open('made')\"",
        setup_command=f"{PYTHON} -c \"open('made', 'w')\"",
        links=["deps"],
    )
    plan = build_plan(repo.path, "HEAD~1", "HEAD")
    results = check(repo.path, "HEAD", plan.probes, settings)
    assert [result.verdict for result in results] == ["not loaded"]
    assert (repo.path / "deps/lib.txt").exists()
    assert not (repo.path / "made").exists()


def test_missing_link_and_failing_setup_are_reported(repo):
    repo.commit({"m.py": "x = 1\n"})
    repo.commit({"m.py": "x = 2\n"})
    plan = build_plan(repo.path, "HEAD~1", "HEAD")
    with pytest.raises(SetupError, match="no such path"):
        check(repo.path, "HEAD", plan.probes, Settings("true", links=["nope"]))
    with pytest.raises(SetupError, match="setup command failed"):
        check(repo.path, "HEAD", plan.probes, Settings("true", setup_command="exit 3"))


def test_api_key_is_hidden_from_the_tests(tmp_path, monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "secret-value")
    monkeypatch.setenv("OTHER", "visible")
    names = "'XAI_API_KEY', 'OTHER'"
    code = f"import os; print([os.environ.get(name) for name in ({names})])"
    assert run_command(f'{PYTHON} -c "{code}"', tmp_path).output == "[None, 'visible']\n"


def test_timeout_also_stops_grandchildren(tmp_path):
    child = "import time, pathlib; time.sleep(3); pathlib.Path('late').touch()"
    (tmp_path / "child.py").write_text(child)
    (tmp_path / "parent.py").write_text(
        "import subprocess, sys; subprocess.run([sys.executable, 'child.py'])"
    )
    started = time.monotonic()
    result = run_command(f"{PYTHON} parent.py", tmp_path, timeout=1)
    assert result.timed_out and not result.passed
    assert time.monotonic() - started < 2.5
    time.sleep(3)
    assert not (tmp_path / "late").exists()


def test_worktree_ignores_hooks(repo):
    commit = repo.commit({"a": "1"})
    hook = repo.path / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch {repo.path}/hook-ran\n")
    hook.chmod(0o755)
    with worktree(repo.path, commit) as tree:
        assert (Path(tree) / "a").exists()
    assert not (repo.path / "hook-ran").exists()


def test_parts_that_only_work_together_are_judged_together(repo):
    """A change of the kind of `x`, in two places that no name connects."""
    before = "x = [1]\ny = 0\nx.append(2)\nz = 0\n"
    after = "x = {1}\ny = 0\nx.add(2)\nz = 0\n"
    settings = Settings(f"{PYTHON} -m pytest -q")
    test = "import m\n\n\ndef test_m():\n    assert {}\n"
    files = {"m.py": after, "test_m.py": test.format("2 in m.x")}
    assert verdicts(repo, {"m.py": before}, files, settings) == {"m.py:1, 3": "unnoticed"}


def test_go_that_does_not_compile_proves_nothing():
    built = "FAIL\texample.com/m [build failed]\nFAIL\n"
    assert could_not_run("go test ./...", built)
    assert not could_not_run("go test ./...", f"--- FAIL: TestA (0.00s)\n{built}")
    assert not could_not_run("go test ./...", "--- FAIL: TestA (0.00s)\nFAIL\nFAIL\tm\t0.1s\n")


def test_rust_that_does_not_compile_proves_nothing():
    built = "error: could not compile `m` (lib) due to 1 previous error\n"
    assert could_not_run("cargo test", built, 101)
    assert not could_not_run("cargo test", "test result: FAILED. 1 passed; 1 failed;\n", 101)


def test_a_failing_test_that_stops_pytest_xdist_counts():
    output = "!!! xdist.dsession.Interrupted: stopping after 1 failures !!!\n{} in 0.31s\n"
    assert not could_not_run("pytest -x -n 2", output.format("1 failed, 7 passed"), 2)
    assert could_not_run("pytest -x -n 2", output.format("1 error"), 2)


def could_not_run(command, output, exit_code=1):
    workspace = Workspace(Path(), Settings(command))
    return workspace.could_not_run(RunResult(exit_code, 0.1, output), "src/m.js")


@pytest.mark.parametrize(
    "output",
    [
        "/tmp/x/src/m.js:3\n\n\n\nSyntaxError: Unexpected end of input\n    at wrapSafe",
        "file:///tmp/x/src/m.js:3\n  a b\n    ^\n\nSyntaxError: Unexpected identifier 'b'\n",
        'Build failed with 1 error:\nsrc/m.js:88:11: ERROR: Expected identifier but found ";"\n',
        "    SyntaxError: /tmp/x/src/m.js: Unexpected token (3:4)\n",
    ],
)
def test_javascript_that_does_not_parse_proves_nothing(output):
    assert could_not_run("npm test", output)
    assert not could_not_run("npm test", output.replace("src/m.js", "src/other.js"))


def test_a_syntax_error_that_the_code_throws_itself_counts():
    output = "SyntaxError: bad input\n    at parse (/tmp/x/src/m.js:7:11)\n    at m.test.js:3:1\n"
    assert not could_not_run("npm test", output)
