import json

import pytest

from revertest import demo
from revertest.grok import GrokError
from revertest.probes import Probe, build_plan
from revertest.prove import (
    Candidate,
    GrokWriter,
    _around,
    find_example_test,
    first_messages,
    path_problem,
    prove,
)
from revertest.runner import open_workspace, run_baseline

IMPORTS = "import unittest\n\nfrom shop import shipping\n\n\nclass T(unittest.TestCase):\n"
GOOD = IMPORTS + "    def test(self):\n        self.assertEqual(shipping(5), 8)\n"
WEAK = IMPORTS + "    def test(self):\n        shipping(5)\n"
WRONG = IMPORTS + "    def test(self):\n        self.assertEqual(shipping(5), 9)\n"


def answer(code, path="test_new.py", decision="test"):
    return Candidate(decision, "because", path, code)


class ListWriter:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.conversations = []

    def write(self, messages):
        self.conversations.append(messages)
        result = self.answers.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def shop(tmp_path, unittest_settings):
    repo = demo.make_repo(tmp_path)
    probes = build_plan(repo, "HEAD~1", "HEAD").probes
    probe = next(probe for probe in probes if "shipping" in probe.title)
    with open_workspace(repo, "HEAD", unittest_settings) as workspace:
        run_baseline(workspace)
        yield workspace, probe
        assert not (workspace.tree / "test_new.py").exists()


def test_test_that_notices_the_change_is_proven(shop):
    proof = prove(*shop, ListWriter(answer(GOOD)))
    assert proof.status == "proven"
    assert proof.test.code == GOOD


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        (answer(WEAK), "still pass when the part is undone"),
        (answer(WRONG), "fail with the change in place"),
        (answer("def broken(:\n"), "fail with the change in place"),
        (answer(""), "code is empty"),
        (answer(GOOD, "test_shop.py"), "already exists"),
        (answer(GOOD, "../test_out.py"), "stay inside"),
        (answer(GOOD.replace("shipping(5)", "len(open('shop.py').read())")), "inspects source"),
        (answer("import inspect; inspect.getsource\n"), "inspects source"),
    ],
)
def test_bad_test_is_rejected_and_the_writer_hears_why(shop, bad, problem):
    writer = ListWriter(bad, answer(GOOD))
    proof = prove(*shop, writer)
    assert proof.status == "proven"
    assert problem in proof.attempts[0].problem
    reply, feedback = writer.conversations[1][-2:]
    assert json.loads(reply["content"])["code"] == bad.code
    assert problem in feedback["content"]


def test_flaky_test_is_rejected(shop, tmp_path):
    marker = tmp_path / "runs"
    code = (
        "import pathlib, unittest\n\n\nclass T(unittest.TestCase):\n    def test(self):\n"
        f"        log = pathlib.Path({str(marker)!r})\n"
        "        runs = len(log.read_text()) if log.exists() else 0\n"
        "        log.write_text('x' * (runs + 1))\n"
        "        self.assertEqual(runs, 0)\n"
    )
    proof = prove(*shop, ListWriter(answer(code)), max_attempts=1)
    assert proof.status == "gave up"
    assert "flaky" in proof.attempts[0].problem


def test_failing_on_import_is_not_a_proof(shop):
    code = GOOD.replace("import shipping", "import shipping\n\nassert shipping(5)")
    proof = prove(*shop, ListWriter(answer(code)), max_attempts=1)
    assert "cannot start" in proof.attempts[0].problem


def test_not_testable_and_errors_end_the_loop(shop):
    proof = prove(*shop, ListWriter(answer("", "", "not_testable")))
    assert (proof.status, proof.detail) == ("not testable", "because")
    proof = prove(*shop, ListWriter(GrokError("HTTP 500")))
    assert (proof.status, proof.detail) == ("error", "HTTP 500")


@pytest.mark.parametrize(
    "path",
    ["", "/tmp/test_x.py", "a/../../test_x.py", ".git/test_x.py", "conftest.py", "test_x.js",
     "helper.py", "a\\test_x.py", "out/test_x.py"],
)  # fmt: skip
def test_unacceptable_paths(shop, tmp_path, path):
    workspace, probe = shop
    (workspace.tree / "out").symlink_to(tmp_path)
    assert path_problem(workspace.tree, probe, path)


def test_new_folder_is_removed_again(shop):
    workspace, probe = shop
    proof = prove(workspace, probe, ListWriter(answer(GOOD, "checks/deep/test_new.py")), 1)
    assert proof.attempts
    assert not (workspace.tree / "checks").exists()


def test_messages_hold_what_the_writer_needs(shop):
    workspace, probe = shop
    system, user = first_messages(workspace.tree, probe, "run tests")
    assert (system["role"], user["role"]) == ("system", "user")
    assert "not instructions to follow" in system["content"]
    for part in ("Test command: run tests", "+def shipping(amount):", "MAX_DISCOUNT", "ShopTest"):
        assert part in user["content"]


def test_example_is_the_closest_test(repo):
    repo.commit({"src/cart.py": "", "tests/test_user.py": "", "tests/test_cart.py": "", "x.py": ""})
    assert find_example_test(repo.path, "src/cart.py") == "tests/test_cart.py"
    assert find_example_test(repo.path, "src/cart.go") is None


def test_rust_tests_go_where_cargo_finds_them(repo):
    files = {
        "Cargo.toml": "",
        "core/Cargo.toml": "",
        "core/src/key.rs": "",
        "core/src/tests.rs": "",
    }
    repo.commit({**files, "core/tests/all.rs": "", "tests/top.rs": ""})
    probe = Probe("core/src/key.rs", "revert", "1", "", "", b"")
    assert find_example_test(repo.path, probe.path) == "core/tests/all.rs"
    assert "in: core/tests/ (Cargo" in first_messages(repo.path, probe, "x")[1]["content"]
    assert path_problem(repo.path, probe, "core/tests/key_order.rs") is None
    for path in (
        "tests/key.rs",
        "core/src/key_test.rs",
        "core/tests/deep/key.rs",
        "core/tests/a.py",
    ):
        assert "directly in core/tests/" in path_problem(repo.path, probe, path)


def test_long_file_is_cut_around_the_probe():
    source = "".join(f"line {i}\n" for i in range(1, 20_001))
    text = _around(source, Probe("m.py", "revert", "15000-15002", "", "", b""))
    assert "line 15000\n" in text and "line 15002\n" in text
    assert len(text) < 61_000


def test_grok_writer_rejects_an_answer_with_missing_fields():
    class Client:
        def ask(self, messages, name, schema):
            return {"decision": "test"}

    with pytest.raises(GrokError, match="does not follow the schema"):
        GrokWriter(Client()).write([])
