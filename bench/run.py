"""Have Grok close real gaps, and write down what happened.

Each case is a part of a real commit that no test in the project notices. For eight of the first
twelve, a test should exist. The other four change nothing that a user of the code could see, and
the right answer is that there is nothing to test. Those twelve cases and the expected answers were
fixed before the first run. The two from xAI's own SDKs were added later.

    python bench/run.py --gaps-only          # only confirm that the gaps are there; needs no key
    XAI_API_KEY=... python bench/run.py      # the real thing

It needs git, uv, Go, Node and Rust, and Linux with sudo, because the tests run without network.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = "grok-4.7"
REVERTEST = [sys.executable, str(HERE.parent / "bin" / "revertest")]
# US dollars for a million tokens in and out, from https://docs.grok.com/developers/models/grok-4.7
# on 2026-12-25. Only used to work out the worst case.
PRICE_IN, PRICE_OUT = 2.00, 6.00
ATTEMPTS = 3
CASE_BUDGET = 0.30  # no new request for a case after this
# The API has no limit for the reasoning in one answer. The longest one so far had 37,638 tokens.
LONG_OUTPUT = 40_000
# revertest sends at most 60,000 characters of code, 16,000 of an example test and three rejected
# answers. 40,000 tokens is more than that can be.
MAX_INPUT = 40_000


def cost(tokens_in: int, tokens_out: int) -> float:
    return (tokens_in * PRICE_IN + tokens_out * PRICE_OUT) / 1_000_000


class Budget:
    """A case only starts if there is enough left for a case that goes badly."""

    def __init__(self, limit: float):
        self.left = limit
        self.running = 0
        self.changed = threading.Condition()
        self.worst = CASE_BUDGET + cost(MAX_INPUT, LONG_OUTPUT)

    def reserve(self) -> bool:
        with self.changed:
            while self.left < self.worst and self.running:
                self.changed.wait()  # a running case may cost less than its worst case
            if self.left < self.worst:
                return False
            self.left -= self.worst
            self.running += 1
            return True

    def settle(self, spent: float | None) -> None:
        with self.changed:
            self.left += self.worst - (self.worst if spent is None else spent)
            self.running -= 1
            self.changed.notify_all()


def run_case(case: dict, folder: Path, args: argparse.Namespace) -> dict:
    repo = folder / case["name"]
    log = (folder / f"{case['name']}.log").open("w")

    def sh(command: list[str] | str, cwd: Path = folder, env: dict | None = None) -> int:
        print(f"$ {command if isinstance(command, str) else shlex.join(command)}", file=log)
        log.flush()
        shell = isinstance(command, str)
        done = subprocess.run(command, shell=shell, cwd=cwd, env=env, stdout=log, stderr=log)
        return done.returncode

    result = {key: case[key] for key in ("name", "repo", "commit", "part", "expect", "why")}
    without_key = {name: value for name, value in os.environ.items() if name != "XAI_API_KEY"}
    if (
        sh(["git", "clone", "--quiet", case["repo"], str(repo)])
        or sh(["git", "checkout", "--quiet", case["commit"]], repo)
        or sh(case["prepare"], repo, without_key)
    ):
        return result | {"status": "error", "detail": "it could not be prepared", "dollars": 0}

    test = case["test"].replace("$REPO", str(repo))
    report = folder / f"{case['name']}.json"
    command = [
        *REVERTEST, "check" if args.gaps_only else "prove", f"{case['commit']}~1",
        "--head", case["commit"], "--only", case["part"], "--json", str(report),
        "--test", shlex.join([str(HERE / "offline.sh"), test]),
    ]  # fmt: skip
    if "link" in case:
        command += ["--link", case["link"]]
    if not args.gaps_only:
        command += ["--attempts", str(ATTEMPTS), "--budget", str(CASE_BUDGET)]
        command += ["--model", MODEL, "--out", str(folder / "tests" / case["name"])]
    code = sh(command, repo)
    if code or not report.exists():
        return result | {"status": "error", "detail": f"revertest ended with {code}"}
    found = json.loads(report.read_text())
    verdict = found["results"][0]["verdict"]
    if verdict != "unnoticed":
        return result | {"status": "error", "detail": f"no gap here: {verdict}", "dollars": 0}
    if args.gaps_only:
        return result | {"status": "gap"}
    proof, usage = found["proofs"][0], found["usage"]
    return result | {
        "status": proof["status"],
        "detail": proof["detail"],
        "test_path": proof["test_path"],
        "attempts": proof["attempts"],
        "usage": usage,
        # Unknown after an error: a request that was cut off can still cost something.
        "dollars": usage["dollars"] if proof["status"] != "error" else None,
    }


def as_markdown(results: list[dict]) -> str:
    lines = [
        "| Change | Part | Expected | Result | Tries turned down | Tokens in / out |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        usage = r.get("usage") or {}
        tokens = f"{usage['input_tokens']:,} / {usage['output_tokens']:,}" if usage else ""
        link = f"[{r['name']}]({r['repo']}/commit/{r['commit']})"
        tries = sum(bool(attempt["problem"]) for attempt in r["attempts"]) if usage else ""
        lines.append(
            f"| {link} | `{r['part']}` | {r['expect']} | {r['status']} | {tries} | {tokens} |"
        )
    used = [r["usage"] for r in results if r.get("usage")]
    if used:
        requests, tokens_in, tokens_out, dollars = (
            sum(usage[name] for usage in used)
            for name in ("requests", "input_tokens", "output_tokens", "dollars")
        )
        lines += [
            "",
            f"{MODEL}: {requests} requests, {tokens_in:,} tokens in, {tokens_out:,} out, "
            f"${dollars:.2f}.",
        ]
    notes = [f"- **{r['name']}**: {r['detail']}" for r in results if r.get("detail")]
    return "\n".join([*lines, "", *notes]).rstrip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="*", help="cases to run (default: all)")
    parser.add_argument("--gaps-only", action="store_true", help="confirm the gaps, ask no model")
    parser.add_argument("--budget", type=float, default=2.00, help="in US dollars (default: 2)")
    parser.add_argument("--out", type=Path, default=Path("bench-results"))
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()

    cases = json.loads((HERE / "cases.json").read_text())
    if args.names:
        cases = [case for case in cases if case["name"] in args.names]
    folder = args.out.resolve()
    folder.mkdir(parents=True)

    budget = Budget(args.budget)

    def work(case: dict) -> dict:
        if not args.gaps_only and not budget.reserve():
            result = {**case, "status": "not run", "detail": "the budget does not allow it"}
        else:
            result = run_case(case, folder, args)
            if not args.gaps_only:
                budget.settle(result.get("dollars"))
        print(f"{case['name']}: {result['status']}", flush=True)
        return result

    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(work, cases))
    (folder / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    (folder / "results.md").write_text(as_markdown(results))
    return any(result["status"] == "error" for result in results)


if __name__ == "__main__":
    sys.exit(main())
