"""Turn results into text for a terminal, Markdown for a pull request, or JSON."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from revertest import __version__
from revertest.probes import Skipped
from revertest.prove import Proof
from revertest.runner import INCONCLUSIVE, NOT_LOADED, NOTICED, UNNOTICED, ProbeResult

DIFF_LINES = 14
DIFF_WIDTH = 200
EXPLANATIONS = {
    UNNOTICED: "the tests still pass with this undone",
    NOT_LOADED: "the tests pass even when this file is broken, so they never load it",
    INCONCLUSIVE: "undoing this stops the tests from running, which proves nothing",
}


@dataclass
class Report:
    base: str
    head: str
    test_command: str
    baseline_seconds: float
    results: list[ProbeResult]
    skipped: list[Skipped]
    proofs: list[Proof] = field(default_factory=list)
    skipped_tests: int = 0
    usage: dict[str, float] | None = None  # requests, tokens and cost, if a model was asked

    def with_verdict(self, verdict: str) -> list[ProbeResult]:
        return [result for result in self.results if result.verdict == verdict]

    @property
    def gaps(self) -> list[ProbeResult]:
        return [r for r in self.results if r.verdict in (UNNOTICED, NOT_LOADED)]

    @property
    def summary(self) -> str:
        if not self.results:
            return "There is nothing in this change to probe."
        counts = Counter(result.verdict for result in self.results)
        text = f"{counts[NOTICED]} of {len(self.results)} probed changes are noticed by the tests"
        others = [f"{counts[v]} {v}" for v in (UNNOTICED, NOT_LOADED, INCONCLUSIVE) if counts[v]]
        return f"{text} ({', '.join(others)})." if others else f"{text}."

    @property
    def warnings(self) -> list[str]:
        """Reasons to doubt the gaps, which come from the setup rather than from the tests."""
        warnings = []
        if self.results and all(result.verdict == NOT_LOADED for result in self.results):
            text = "The tests never loaded any changed file. "
            if any(result.probe.path.endswith(".py") for result in self.results):
                text += (
                    "They may be importing an installed copy instead of the checkout. Try putting "
                    "PYTHONPATH=. or PYTHONPATH=src in front of the test command."
                )
            else:
                text += "The test command may leave out the package or feature that they belong to."
            warnings.append(text)
        if self.gaps and self.skipped_tests:
            warnings.append(
                f"Tests skipped here: {self.skipped_tests}. A gap may only mean that the test for "
                "it is one of those."
            )
        return warnings

    def as_json(self) -> dict:
        return {
            "revertest": __version__,
            "base": self.base,
            "head": self.head,
            "test_command": self.test_command,
            "baseline_seconds": round(self.baseline_seconds, 2),
            "summary": self.summary,
            "warnings": self.warnings,
            "results": [
                {
                    "path": result.probe.path,
                    "lines": result.probe.label,
                    "kind": result.probe.kind,
                    "probe": result.probe.title,
                    "verdict": result.verdict,
                    "note": result.note,
                    "diff": result.probe.diff,
                }
                for result in self.results
            ],
            "skipped": [vars(skipped) for skipped in self.skipped],
            "usage": self.usage,
            "proofs": [
                {
                    "location": proof.probe.location,
                    "status": proof.status,
                    "detail": proof.detail,
                    "test_path": proof.test.path if proof.test else None,
                    "attempts": [
                        {"path": a.candidate.path, "code": a.candidate.code, "problem": a.problem}
                        for a in proof.attempts
                    ],
                }
                for proof in self.proofs
            ],
        }


def as_text(report: Report) -> str:
    lines = []
    for verdict in (UNNOTICED, NOT_LOADED, INCONCLUSIVE):
        results = report.with_verdict(verdict)
        if not results:
            continue
        lines += [f"{verdict.upper()}: {EXPLANATIONS[verdict]}", ""]
        for result in results:
            lines.append(f"  {result.probe.location}  {result.probe.title}")
            if verdict != INCONCLUSIVE:
                lines += [f"    {line}" for line in shorten(result.probe.diff)]
            lines.append("")
    if report.skipped:
        lines.append("Not probed:")
        lines += [f"  {skipped.location}  {skipped.reason}" for skipped in report.skipped]
        lines.append("")
    lines.append(report.summary)
    for warning in report.warnings:
        lines += ["", f"Note: {warning}"]
    return "\n".join(lines)


def as_markdown(report: Report) -> str:
    lines = ["### revertest", "", report.summary, ""]
    for warning in report.warnings:
        lines += [f"> {warning}", ""]
    for verdict in (UNNOTICED, NOT_LOADED):
        for result in report.with_verdict(verdict):
            diff = "\n".join(shorten(result.probe.diff))
            longest = max(map(len, re.findall(r"`{3,}", diff)), default=2)
            fence = "`" * (longest + 1)
            place = result.probe.location.replace("`", "'")
            lines += [f"**`{place}`**: {EXPLANATIONS[verdict]}.", ""]
            lines += [f"{fence}diff", diff, fence, ""]
    for proof in report.proofs:
        if proof.test:
            lines.append(f"- `{proof.probe.location}`: new test proven, `{proof.test.path}`")
        else:
            lines.append(f"- `{proof.probe.location}`: {proof.status}")
    return "\n".join(lines).rstrip() + "\n"


def shorten(diff: str) -> list[str]:
    lines = [
        line if len(line) <= DIFF_WIDTH else f"{line[:DIFF_WIDTH]} ..."
        for line in diff.splitlines()
    ]
    if len(lines) <= DIFF_LINES:
        return lines
    return [*lines[: DIFF_LINES - 1], f"... {len(lines) - DIFF_LINES + 1} more lines"]
