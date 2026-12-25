"""The command line."""

from __future__ import annotations

import argparse
import io
import json
import os
import signal
import sys
from pathlib import Path

from revertest import __version__, demo, git
from revertest.grok import DEFAULT_MODEL, GrokClient, GrokError
from revertest.probes import Plan, Probe, build_plan
from revertest.prove import GrokWriter, Proof, Writer, first_messages, prove
from revertest.report import Report, as_markdown, as_text
from revertest.runner import ProbeResult, Settings, SetupError, check, open_workspace, run_baseline

OK, GAPS_FOUND, FAILED = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # Code and file names can hold characters that the terminal cannot show.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    # Exit through the `finally` blocks when a CI job is cancelled, to remove the worktrees.
    signal.signal(signal.SIGTERM, lambda number, frame: sys.exit(128 + number))
    try:
        return args.run(args)
    except (git.GitError, SetupError, GrokError) as error:
        print(f"revertest: {error}", file=sys.stderr)
        return FAILED
    except KeyboardInterrupt:
        print("\nrevertest: stopped", file=sys.stderr)
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="revertest",
        description="Find the changes in a branch that no test notices.",
    )
    parser.add_argument("--version", action="version", version=f"revertest {__version__}")
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("base", nargs="?", help="what to compare with (default: the main branch)")
    shared.add_argument("--head", default="HEAD", help="the change to check (default: HEAD)")
    shared.add_argument("--uncommitted", action="store_true",
                        help="include uncommitted changes and new files")  # fmt: skip
    shared.add_argument("--test", metavar="CMD", help="test command (default: guessed)")
    shared.add_argument("--setup", metavar="CMD", help="run once in each temporary checkout")
    shared.add_argument("--link", metavar="PATH", action="append", default=[],
                        help="link an untracked path, such as node_modules, into it")  # fmt: skip
    shared.add_argument("--include", metavar="GLOB", action="append", default=[],
                        help="probe files that would be skipped, such as '*.sql'")  # fmt: skip
    shared.add_argument("--exclude", metavar="GLOB", action="append", default=[])
    shared.add_argument("--only", metavar="FILE:LINES", action="append", default=[],
                        help="probe just this part, named as in the report")  # fmt: skip
    shared.add_argument("--timeout", type=float, metavar="SECONDS",
                        help="for one test run (default: four times the first run)")  # fmt: skip
    shared.add_argument("--jobs", type=int, default=1, metavar="N",
                        help="check N files at a time")  # fmt: skip
    shared.add_argument("--json", type=Path, metavar="FILE", help="also write a JSON report")
    shared.add_argument("--markdown", type=Path, metavar="FILE", help="also write Markdown")

    cmd = commands.add_parser("check", parents=[shared],
                              help="undo each change and see if the tests notice")  # fmt: skip
    cmd.add_argument("--list", action="store_true", help="show the probes without running them")
    cmd.add_argument("--strict", action="store_true", help="exit with 1 if there are gaps")
    cmd.set_defaults(run=run_check)

    cmd = commands.add_parser("prove", parents=[shared],
                              help="check, then have Grok write the missing tests")  # fmt: skip
    cmd.add_argument("--max-gaps", type=int, default=3, metavar="N",
                     help="stop after N gaps (default: 3)")  # fmt: skip
    cmd.add_argument("--attempts", type=int, default=3, metavar="N",
                     help="tries for each gap (default: 3)")  # fmt: skip
    cmd.add_argument("--model", default=DEFAULT_MODEL)
    cmd.add_argument("--effort", choices=["low", "medium", "high", "xhigh"], default="medium",
                     help="how long Grok thinks (default: medium)")  # fmt: skip
    cmd.add_argument("--budget", type=float, metavar="DOLLARS",
                     help="send no new request once this much is spent")  # fmt: skip
    cmd.add_argument("--out", type=Path, default=Path(".revertest"), metavar="DIR",
                     help="where proven tests go (default: .revertest)")  # fmt: skip
    cmd.add_argument("--dry-run", action="store_true",
                     help="print what would be sent to Grok; needs no API key")  # fmt: skip
    cmd.set_defaults(run=run_prove)

    cmd = commands.add_parser("demo", help="try it on a small made-up project; needs no API key")
    cmd.set_defaults(run=demo.run)
    return parser


def say(message: str = "") -> None:
    """Progress goes to stderr, so that stdout holds only the report."""
    print(message, file=sys.stderr, flush=True)


def guess_test_command(root: Path) -> str:
    if (root / "Cargo.toml").exists():
        return "cargo test"
    if (root / "go.mod").exists():
        return "go test ./..."
    if (root / "package.json").exists():
        return "npm test"
    python_files = ("pyproject.toml", "setup.py", "setup.cfg", "pytest.ini", "tox.ini")
    if any((root / name).exists() for name in python_files):
        return "python -m pytest -q -x"
    raise SetupError("could not guess how to run the tests; pass --test 'your command'")


def prepare(args: argparse.Namespace) -> tuple[Path, str, str, Settings, Plan]:
    for path in (args.json, args.markdown):
        if path:  # better to fail now than after the last test run
            _make_room(path)
    root = git.repo_root(Path.cwd())
    head = git.snapshot_uncommitted(root) if args.uncommitted else git.resolve(root, args.head)
    if args.head == "HEAD" and not args.uncommitted and git.has_uncommitted(root):
        say("Uncommitted changes and new files are left out. Add --uncommitted to include them.")
    base = git.merge_base(root, args.base or git.default_base(root), head)
    if base == head:
        raise SetupError("there is nothing to check: the base already contains the change")
    settings = Settings(
        test_command=args.test or guess_test_command(root),
        setup_command=args.setup,
        links=args.link,
        timeout=args.timeout,
        jobs=max(1, args.jobs),
    )
    plan = build_plan(root, base, head, args.include, args.exclude)
    if args.only:
        plan = Plan(choose(plan.probes, args.only))
    return root, base, head, settings, plan


def choose(probes: list[Probe], names: list[str]) -> list[Probe]:
    """The probes with these names. "a.py:1, 3" names two that were judged together."""
    wanted = set()
    for name in names:
        path, _, lines = name.rpartition(":")
        parts = {f"{path}:{line}" for line in lines.split(", ")}
        if missing := parts - {probe.location for probe in probes}:
            raise SetupError(f"no part is called {min(missing)}; `check --list` shows the names")
        wanted |= parts
    return [probe for probe in probes if probe.location in wanted]


def _make_room(path: Path) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise SetupError(f"cannot write to {path}: {error.strerror}") from None
    if path.is_dir() or not os.access(path if path.exists() else path.parent, os.W_OK):
        raise SetupError(f"cannot write to {path}")


def run_probes(root: Path, base: str, head: str, settings: Settings, plan: Plan) -> Report:
    say(f"Comparing {base[:9]} with {head[:9]}, testing with: {settings.test_command}")
    baseline = None
    done = 0

    def on_baseline(result) -> None:
        nonlocal baseline
        baseline = result
        say(f"Tests pass with the full change ({result.seconds:.1f}s). "
            f"Parts to probe: {len(plan.probes)}.")  # fmt: skip

    def on_result(result: ProbeResult) -> None:
        nonlocal done
        done += result.probe.kind != "group"
        count = "together" if result.probe.kind == "group" else f"{done}/{len(plan.probes)}"
        note = f" ({result.note})" if result.note else ""
        say(f"  [{count}] {result.verdict:<12} "
            f"{result.probe.location}  {result.probe.title}{note}")  # fmt: skip

    results = []
    if plan.probes:
        results = check(root, head, plan.probes, settings, on_result, on_baseline)
    say()
    return Report(
        base,
        head,
        settings.test_command,
        baseline.seconds if baseline else 0.0,
        results,
        plan.skipped,
        skipped_tests=baseline.skipped_tests if baseline else 0,
    )


def write_reports(args: argparse.Namespace, report: Report) -> None:
    if args.json:
        args.json.write_text(json.dumps(report.as_json(), indent=2) + "\n", encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(as_markdown(report), encoding="utf-8", errors="backslashreplace")


def run_check(args: argparse.Namespace) -> int:
    root, base, head, settings, plan = prepare(args)
    if args.list:
        for probe in plan.probes:
            print(f"{probe.location}  {probe.title}")
        for skipped in plan.skipped:
            print(f"{skipped.location}  not probed: {skipped.reason}")
        return OK
    report = run_probes(root, base, head, settings, plan)
    print(as_text(report))
    write_reports(args, report)
    return GAPS_FOUND if args.strict and report.gaps else OK


def run_prove(args: argparse.Namespace) -> int:
    # Before the test runs, so that a missing key does not cost anybody ten minutes.
    writer = None
    if not args.dry_run:
        writer = GrokWriter(GrokClient.from_environment(args.model, args.effort, args.budget))
    root, base, head, settings, plan = prepare(args)
    report = run_probes(root, base, head, settings, plan)
    print(as_text(report))

    # With a whole new file gone, a test can only fail on import, which proves nothing.
    gaps = [result for result in report.gaps if result.probe.kind != "delete"]
    chosen = gaps[: args.max_gaps]
    if len(gaps) > len(chosen):
        say(f"Working on the first {len(chosen)} of {len(gaps)} gaps. Raise --max-gaps for more.")
    if chosen:
        with open_workspace(root, head, settings) as workspace:
            if writer is None:
                for result in chosen:
                    messages = first_messages(workspace.tree, result.probe, settings.test_command)
                    print(f"\n--- would send for {result.probe.location} ---\n")
                    print("\n\n".join(message["content"] for message in messages))
            else:
                run_baseline(workspace)
                report.proofs = [
                    prove_one(workspace, result, writer, args.attempts) for result in chosen
                ]
                save_tests(args.out, report.proofs)
                usage = writer.client.usage
                report.usage = vars(usage)
                say(f"{usage.requests} requests to {args.model}: {usage.input_tokens} tokens in, "
                    f"{usage.output_tokens} out, ${usage.dollars:.2f}.")  # fmt: skip
    write_reports(args, report)
    return OK


def prove_one(workspace, result: ProbeResult, writer: Writer, attempts: int) -> Proof:
    say(f"Writing a test for {result.probe.location} ...")
    proof = prove(workspace, result.probe, writer, attempts, lambda text: say(f"  {text}"))
    print(f"\n{proof.status.upper()}  {result.probe.location}\n  {proof.detail}")
    return proof


def save_tests(folder: Path, proofs: list[Proof]) -> None:
    """Write proven tests outside the test suite. Moving them in is for a person to decide."""
    taken = set()
    if any(proof.test for proof in proofs) and not folder.exists():
        folder.mkdir(parents=True)
        (folder / ".gitignore").write_text("*\n")  # `--uncommitted` must not pick these up
    for proof in proofs:
        if not proof.test:
            continue
        wanted = target = folder / proof.test.path
        number = 2
        while target in taken or target.exists():
            target = wanted.with_name(f"{wanted.stem}_{number}{wanted.suffix}")
            number += 1
        taken.add(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(proof.test.code, encoding="utf-8")
        print(f"  saved {target}")
