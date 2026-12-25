import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from revertest import cli, demo

UNITTEST = f"{shlex.quote(sys.executable)} -m unittest"
PROVEN = demo.CANNED_TESTS[1]


@pytest.fixture
def shop(tmp_path, monkeypatch):
    repo = demo.make_repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    return repo


def test_check_reports_the_gap(shop, tmp_path, capsys):
    files = tmp_path / "r.json", tmp_path / "r.md"
    code = cli.main(["check", "HEAD~1", "--test", UNITTEST, "--strict",
                     "--json", str(files[0]), "--markdown", str(files[1])])  # fmt: skip
    assert code == 1
    output = capsys.readouterr()
    assert "UNNOTICED" in output.out and "shop.py:15-19" in output.out
    assert "3 of 4 probed changes are noticed by the tests (1 unnoticed)." in output.out
    assert "[4/4]" in output.err
    report = json.loads(files[0].read_text())
    assert [r["verdict"] for r in report["results"]].count("unnoticed") == 1
    assert "```diff\n+def shipping(amount):" in files[1].read_text()


def test_progress_of_parts_that_are_judged_together(repo, monkeypatch, capsys):
    base = repo.commit({"m.py": "x = [1]\ny = 0\nx.append(2)\n"})
    test = "import m\n\n\ndef test_m():\n    assert 2 in m.x\n"
    repo.commit({"m.py": "x = {1}\ny = 0\nx.add(2)\n", "test_m.py": test})
    monkeypatch.chdir(repo.path)
    pytest_command = f"{shlex.quote(sys.executable)} -m pytest -q"
    assert cli.main(["check", base, "--test", pytest_command]) == 0
    output = capsys.readouterr()
    assert "Parts to probe: 2." in output.err
    assert "[2/2] inconclusive" in output.err
    assert "[together] unnoticed    m.py:1, 3" in output.err
    assert "0 of 1 probed changes" in output.out


def test_list_runs_nothing(shop, capsys):
    assert cli.main(["check", "HEAD~1", "--list", "--test", "exit 1"]) == 0
    assert "shop.py:15-19  empty the new function shipping()" in capsys.readouterr().out


def test_uncommitted_changes(shop, capsys):
    (shop / "shop.py").write_text(demo.AFTER.replace("return 8", "return 9"))
    assert cli.main(["check", "HEAD", "--uncommitted", "--list", "--test", "x"]) == 0
    assert capsys.readouterr().out == "shop.py:19  put the old code back\n"


def test_uncommitted_new_files_count_and_ignored_ones_do_not(repo, monkeypatch, capsys):
    repo.commit({"a.py": "x = 1\n", ".gitignore": "junk.py\n"})
    repo.write({"new.py": "def f():\n    return 1\n", "junk.py": "y = 2\n", "a.py": "x = 2\n"})
    before = repo.git("status", "--porcelain")
    monkeypatch.chdir(repo.path)
    # A snapshot must not need a name and an email address in the git configuration.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    assert cli.main(["check", "HEAD", "--uncommitted", "--list", "--test", "x"]) == 0
    listed = capsys.readouterr().out
    assert "a.py:1" in listed and "new.py:1-2" in listed and "junk.py" not in listed
    assert repo.git("status", "--porcelain") == before


def test_says_when_uncommitted_work_is_left_out(shop, capsys):
    check = ["check", "HEAD~1", "--list", "--test", "x"]
    cli.main(check)
    assert "left out" not in capsys.readouterr().err
    (shop / "test_new.py").write_text("")
    cli.main([*check, "--uncommitted"])
    cli.main([*check, "--head", "HEAD~0"])
    assert "left out" not in capsys.readouterr().err
    cli.main(check)
    assert "Add --uncommitted" in capsys.readouterr().err


def test_nothing_uncommitted_leaves_the_commits(shop, capsys):
    assert cli.main(["check", "HEAD~1", "--uncommitted", "--list", "--test", "x"]) == 0
    assert "shop.py:15-19" in capsys.readouterr().out
    assert cli.main(["check", "HEAD", "--uncommitted", "--test", "x"]) == 2
    assert "nothing to check" in capsys.readouterr().err


def test_a_second_look_at_one_gap_after_writing_its_test(shop, capsys):
    check = ["check", "HEAD~1", "--uncommitted", "--only", "shop.py:15-19", "--test", UNITTEST]
    weak, good = demo.CANNED_TESTS
    (shop / weak.path).write_text(weak.code)
    assert cli.main([*check, "--strict"]) == 1
    assert "0 of 1 probed changes" in capsys.readouterr().out
    (shop / good.path).write_text(good.code)
    assert cli.main([*check, "--strict"]) == 0
    assert "1 of 1 probed changes" in capsys.readouterr().out


def test_only_takes_the_names_from_the_report(repo, monkeypatch, capsys):
    base = repo.commit({"m.py": "x = [1]\ny = 0\nx.append(2)\n\nz = 1\n"})
    repo.commit({"m.py": "x = {1}\ny = 0\nx.add(2)\n\nz = 2\n"})
    monkeypatch.chdir(repo.path)
    check = ["check", base, "--list", "--test", "x", "--only"]
    assert cli.main([*check, "m.py:1, 3"]) == 0  # two parts that were judged together
    assert [line.split()[0] for line in capsys.readouterr().out.splitlines()] == [
        "m.py:1",
        "m.py:3",
    ]
    assert cli.main([*check, "m.py:2"]) == 2
    assert "no part is called m.py:2" in capsys.readouterr().err


def test_base_and_test_command_are_guessed(shop, capsys):
    git = ["git", "-C", str(shop)]
    subprocess.run([*git, "checkout", "--quiet", "-b", "feature"], check=True)
    subprocess.run([*git, "branch", "--force", "main", "HEAD~1"], check=True)
    (shop / "pyproject.toml").touch()
    assert cli.main(["check", "--list"]) == 0
    assert "shop.py:15-19" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("name", "command"),
    [
        ("Cargo.toml", "cargo test"),
        ("go.mod", "go test ./..."),
        ("package.json", "npm test"),
        ("pyproject.toml", "python -m pytest -q -x"),
    ],
)
def test_guessed_test_commands(tmp_path, name, command):
    (tmp_path / name).touch()
    assert cli.guess_test_command(tmp_path) == command


def test_nothing_to_check(shop, capsys):
    assert cli.main(["check", "HEAD", "--test", "true"]) == 2
    assert "nothing to check" in capsys.readouterr().err


def test_unknown_test_command(shop, capsys):
    assert cli.main(["check", "HEAD~1"]) == 2
    assert "--test" in capsys.readouterr().err


def test_wrong_copy_is_pointed_out(shop, capsys):
    assert cli.main(["check", "HEAD~1", "--test", "true"]) == 0
    assert "installed copy" in capsys.readouterr().out


@pytest.mark.parametrize("target", [".", "shop.py/report.json"])
def test_a_report_that_cannot_be_written_stops_the_run_early(shop, capsys, target):
    assert cli.main(["check", "HEAD~1", "--test", "exit 1", "--json", target]) == 2
    assert "cannot write to" in capsys.readouterr().err


def test_folders_for_reports_are_made(shop):
    assert cli.main(["check", "HEAD~1", "--test", UNITTEST, "--markdown", "new/one/r.md"]) == 0
    assert (shop / "new/one/r.md").read_text().startswith("### revertest")


def test_commits_that_cannot_be_compared(shop, tmp_path, monkeypatch, capsys):
    assert cli.main(["check", "nope", "--test", "x"]) == 2
    assert "there is no commit named 'nope' here" in capsys.readouterr().err

    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "checkout", "--quiet", "--orphan", "alone"], check=True)
    subprocess.run([*git, "commit", "--quiet", "--message", "alone"], check=True)
    assert cli.main(["check", "main", "--test", "x"]) == 2
    assert "they share no history" in capsys.readouterr().err

    clone = tmp_path / "clone"
    branches = ["--no-single-branch", "--branch", "alone"]
    source = f"file://{shop}"
    subprocess.run([*git, "clone", "-q", "--depth=1", *branches, source, clone], check=True)
    monkeypatch.chdir(clone)
    assert cli.main(["check", "origin/main", "--test", "x"]) == 2
    assert "this clone is shallow" in capsys.readouterr().err


def test_code_that_the_terminal_cannot_show(shop):
    (shop / "shop.py").write_text(demo.AFTER + 'SIGN = "\u2192"\n', encoding="utf-8")
    (shop / os.fsdecode(b"b\xff.py")).write_text("x = 1\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "add", "--all"], check=True)
    subprocess.run([*git, "commit", "--quiet", "--message", "odd"], check=True)
    command = [sys.executable, "-m", "revertest", "check", "HEAD~1", "--test", UNITTEST]
    source = str(Path(cli.__file__).parents[1])
    env = {**os.environ, "PYTHONPATH": source, "PYTHONIOENCODING": "ascii"}
    result = subprocess.run([*command, "--markdown", "r.md"], env=env, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert b"\\u2192" in result.stdout and b"b\\udcff.py" in result.stdout
    assert "\u2192" in (shop / "r.md").read_text(encoding="utf-8")


def test_prove_needs_a_key_before_it_runs_anything(shop, capsys):
    assert cli.main(["prove", "HEAD~1", "--test", "exit 1"]) == 2
    assert "XAI_API_KEY is not set" in capsys.readouterr().err


def test_dry_run_shows_the_request_without_a_key(shop, capsys):
    assert cli.main(["prove", "HEAD~1", "--test", UNITTEST, "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert "would send for shop.py:15-19" in output
    assert "You write one missing regression test" in output


def test_prove_saves_only_proven_tests(shop, monkeypatch, capsys):
    """The whole path with a stand-in for the API: one weak answer, then a good one."""
    answers = iter(demo.CANNED_TESTS)
    monkeypatch.setenv("XAI_API_KEY", "test-key")
    monkeypatch.setattr(cli.GrokClient, "ask", lambda *args: vars(next(answers)))
    assert cli.main(["prove", "HEAD~1", "--test", UNITTEST]) == 0
    assert "PROVEN  shop.py:15-19" in capsys.readouterr().out
    assert (shop / ".revertest" / PROVEN.path).read_text() == PROVEN.code


def test_saved_tests_do_not_overwrite_each_other(tmp_path):
    from revertest.probes import Probe
    from revertest.prove import Attempt, Proof

    probe = Probe("m.py", "revert", "1", "", "", b"")
    proofs = [Proof(probe, "proven", [Attempt(PROVEN, "")]) for _ in range(2)]
    cli.save_tests(tmp_path, proofs)
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "test_shipping.py",
        "test_shipping_2.py",
    ]


def test_worktrees_are_removed_when_the_run_is_cancelled(shop):
    command = [sys.executable, "-m", "revertest", "check", "HEAD~1", "--test", "sleep 30"]
    env = {**os.environ, "PYTHONPATH": str(Path(cli.__file__).parents[1])}
    process = subprocess.Popen(command, env=env, stderr=subprocess.DEVNULL)
    listing = ["git", "worktree", "list"]
    deadline = time.monotonic() + 20
    while subprocess.check_output(listing).count(b"\n") < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
    process.terminate()
    assert process.wait(timeout=10) == 128 + signal.SIGTERM
    assert subprocess.check_output(listing).count(b"\n") == 1


def test_demo_runs(capsys):
    assert cli.main(["demo"]) == 0
    assert "attempt 2 proven" in capsys.readouterr().out
