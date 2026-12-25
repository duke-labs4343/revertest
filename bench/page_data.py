"""Write docs/data.js, the data behind the demo page.

    python bench/page_data.py REPORTS

REPORTS is a folder with a `revertest check --json` report for each commit below. The live results
come from docs/live-run.json.
"""

import json
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "docs"
LONGEST = 14  # lines of a part to show
COMMITS = [
    ("mux", "https://github.com/gorilla/mux/commit/10f71ea",
     "mux gets five new methods for metadata on routes. Four of them are tested.", None),
    ("xai", "https://github.com/xai-org/xai-sdk-ts/commit/c3f6966",
     "xAI's own TypeScript SDK gets a client for realtime voice. The tests are thorough: they "
     "notice 35 of its 38 parts. Here are five of them. The one that nothing checks keeps a timer "
     "from holding the program open.",
     ["107-109", "111-113", "163-167", "184-193", "340-342"]),
    ("structlog", "https://github.com/hynek/structlog/commit/ba04ac2",
     "structlog makes async log calls report the thread that they came from. The fix is in several "
     "methods, and the tests do not cover all of them.", None),
    ("tenacity", "https://github.com/jd/tenacity/commit/b6201ec",
     "tenacity fixes how it waits, in its normal and its async code. One of them has a test.",
     None),
]  # fmt: skip


def shorten(diff: str) -> str:
    lines = diff.rstrip().split("\n")
    if len(lines) <= LONGEST + 1:
        return "\n".join(lines)
    return "\n".join([*lines[:LONGEST], f"... {len(lines) - LONGEST} more lines"])


def commit(reports: Path, name: str, url: str, about: str, only: list[str] | None) -> dict:
    report = json.loads((reports / f"{name}.json").read_text())
    parts = []
    for result in report["results"]:
        if only is None or result["lines"] in only:
            part = {key: result[key] for key in ("path", "lines", "verdict")}
            place = (url.rsplit("/", 1)[1], f"{result['path']}:{result['lines']}")
            if test := tests.get(place):
                part["test"] = test
            parts.append(part | {"diff": shorten(result["diff"])})
    title = "xAI SDK" if name == "xai" else name
    return {"name": title, "url": url, "about": about, "summary": report["summary"], "parts": parts}


def live(run: dict) -> dict:
    rows = [
        {key: r[key] for key in ("repo", "commit", "part", "why", "expect", "status")}
        | {"rejected": sum(bool(a["problem"]) for a in r.get("attempts") or [])}
        for r in run["results"]
    ]
    return {"rows": rows}


run = json.loads((DOCS / "live-run.json").read_text())
tests = {
    (r["commit"], r["part"]): {"path": r["test_path"], "code": r["attempts"][-1]["code"].strip()}
    for r in run["results"]
    if r["status"] == "proven"
}
data = {"commits": [commit(Path(sys.argv[1]), *entry) for entry in COMMITS], "live": live(run)}
(DOCS / "data.js").write_text(f"const DATA = {json.dumps(data, indent=1, ensure_ascii=False)};\n")
