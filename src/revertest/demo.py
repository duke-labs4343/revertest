"""A guided run on a small made-up project. It needs no API key and no network."""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from revertest.probes import build_plan
from revertest.prove import Candidate, prove
from revertest.report import Report, as_text
from revertest.runner import RunResult, Settings, check, open_workspace, run_baseline

BEFORE = '''\
"""Prices for a small shop."""


def total(prices):
    return sum(prices)


def label(amount):
    return "$" + str(amount)
'''

AFTER = '''\
"""Prices for a small shop."""

MAX_DISCOUNT = 50


def total(prices, discount=0):
    discount = min(discount, MAX_DISCOUNT)
    return sum(prices) * (100 - discount) / 100


def label(amount):
    return f"${amount:.2f}"


def shipping(amount):
    """Orders of 100 or more ship for free."""
    if amount >= 100:
        return 0
    return 8
'''

TESTS_BEFORE = """\
import unittest

from shop import total


class TotalTest(unittest.TestCase):
    def test_adds_prices(self):
        self.assertEqual(total([10, 20]), 30)
"""

TESTS_AFTER = """\
import unittest

from shop import label, shipping, total


class ShopTest(unittest.TestCase):
    def test_adds_prices(self):
        self.assertEqual(total([10, 20]), 30)

    def test_discount(self):
        self.assertEqual(total([100], discount=20), 80)

    def test_label(self):
        self.assertEqual(label(5), "$5.00")

    def test_shipping_runs(self):
        shipping(20)
"""

CANNED_TESTS = [
    Candidate(
        decision="test",
        reason="Checks that small orders pay for shipping.",
        path="test_shipping.py",
        code="""\
import unittest

from shop import shipping


class ShippingTest(unittest.TestCase):
    def test_no_error(self):
        self.assertFalse(isinstance(shipping(20), Exception))
""",
    ),
    Candidate(
        decision="test",
        reason="Pins down both sides of the free shipping limit.",
        path="test_shipping.py",
        code="""\
import unittest

from shop import shipping


class ShippingTest(unittest.TestCase):
    def test_free_from_100(self):
        self.assertEqual(shipping(100), 0)
        self.assertEqual(shipping(99), 8)
""",
    ),
]


class CannedWriter:
    """Plays the part of Grok with two answers written by hand for this demo."""

    def __init__(self):
        self.answers = iter(CANNED_TESTS)

    def write(self, messages: list[dict]) -> Candidate:
        return next(self.answers)


def make_repo(folder: Path) -> Path:
    """Create a repository with two commits: the shop, and a change to it."""
    repo = folder / "shop"
    repo.mkdir()

    def git(*args: str) -> None:
        identity = ["-c", "user.name=demo", "-c", "user.email=demo@example.com"]
        subprocess.run(["git", *identity, *args], cwd=repo, check=True, capture_output=True)

    git("init", "--quiet", "--initial-branch=main")
    for message, source, tests in (
        ("Add shop", BEFORE, TESTS_BEFORE),
        ("Add discounts and shipping", AFTER, TESTS_AFTER),
    ):
        (repo / "shop.py").write_text(source)
        (repo / "test_shop.py").write_text(tests)
        git("add", ".")
        git("-c", "commit.gpgsign=false", "commit", "--quiet", "--message", message)
    return repo


def run(args: argparse.Namespace | None = None) -> int:
    with tempfile.TemporaryDirectory(prefix="revertest-demo-") as folder:
        repo = make_repo(Path(folder))
        settings = Settings(test_command=f"{shlex.quote(sys.executable)} -m unittest")
        plan = build_plan(repo, "HEAD~1", "HEAD")

        print("A made-up shop got discounts, nicer labels and shipping costs in one commit.")
        print("Its tests pass. Now each change is undone in turn, to see if they notice.\n")

        def on_baseline(result: RunResult) -> None:
            print(f"Tests pass with the full change ({result.seconds:.1f}s).")

        results = check(
            repo, "HEAD", plan.probes, settings,
            lambda r: print(f"  {r.verdict:<12} {r.probe.location}  {r.probe.title}"),
            on_baseline,
        )  # fmt: skip
        report = Report("HEAD~1", "HEAD", "python -m unittest", 0, results, plan.skipped)
        print("\n" + as_text(report))

        gap = next(r for r in report.gaps if "shipping" in r.probe.title)
        print("\n" + "-" * 72)
        print("Next step: a missing test. `revertest prove` asks Grok for it. This demo uses two")
        print("answers written by hand instead, so that you can see how they are judged.\n")
        print(f"Gap: {gap.probe.location}  {gap.probe.title}")
        with open_workspace(repo, "HEAD", settings) as workspace:
            run_baseline(workspace)
            proof = prove(workspace, gap.probe, CannedWriter(), log=lambda text: print(f"  {text}"))
        print(f"  attempt {len(proof.attempts)} {proof.status}: {proof.detail}\n")
        print("The accepted test passes with the change and fails without it:\n")
        print("\n".join(f"    {line}" for line in proof.test.code.splitlines()))
    return 0
