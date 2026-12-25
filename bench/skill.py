"""Give the real Grok Build, with the real Grok, the revertest skill and a real commit.

bench/run.py is about `revertest prove`. This is about the plugin: Grok Build gets a commit that is
checked out and one line, "/revertest HEAD~1". Everything after that is up to Grok. In the end this
script, not Grok, checks if a test notices the part now, and if any code was changed.

    python bench/skill.py mux-metadata-contains --budget 1 <<< "$XAI_API_KEY"

The API key comes in on standard input. It stays with a relay on this machine, which passes the
requests on to xAI and stops at the budget. Grok Build and the commands it runs never see the key.
It needs grok (npm install -g @xai-official/grok), Linux, and what the cases need.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from run import HERE, LONG_OUTPUT, MODEL, REVERTEST, cost

sys.path.insert(0, str(HERE.parent / "src"))
from revertest.classify import is_test  # noqa: E402

API = "https://api.grok.com/v1"
TURNS = 40
MINUTES = 15  # for each case


class Relay(BaseHTTPRequestHandler):
    """Passes requests on with the key, and refuses one that is likely to go over the budget."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        body["reasoning_effort"] = "medium"  # as in `revertest prove`
        if body.get("stream"):
            body["stream_options"] = {"include_usage": True}
        data = json.dumps(body, ensure_ascii=False).encode()
        worst = cost(len(data) // 2, LONG_OUTPUT)  # a token is longer than two bytes on average
        with self.server.lock:
            allowed = self.server.left >= worst
            self.server.left -= worst if allowed else 0
        if not allowed:
            self.server.refused += 1
            return self.answer(402, b'{"error": "The budget for this run is spent."}')
        request = urllib.request.Request(self.server.api + self.path.removeprefix("/v1"), data)
        request.add_header("Authorization", f"Bearer {self.server.key}")
        request.add_header("Content-Type", "application/json")
        if body.get("tools"):
            self.server.messages = body["messages"]
        usage = None
        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                self.send_response(response.status)
                self.send_header("Content-Type", response.headers["Content-Type"])
                self.end_headers()
                listening = True
                for line in response:
                    usage = read_usage(line) or usage
                    try:
                        if listening:
                            self.wfile.write(line)
                            self.wfile.flush()
                    except ConnectionError:
                        # Grok Build hangs up when it has what it needs. The price comes last.
                        listening = False
        except urllib.error.HTTPError as error:
            self.answer(error.code, error.read())
            usage = {} if error.code < 500 else None  # a request that was turned down is free
        finally:
            spent = worst if usage is None else dollars(usage)
            with self.server.lock:
                self.server.left += worst - spent
                self.server.requests += 1
                self.server.tokens_in += (usage or {}).get("prompt_tokens", 0)
                self.server.tokens_out += (usage or {}).get("completion_tokens", 0)

    def do_GET(self):
        self.answer(404, b"{}")

    def answer(self, status: int, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def read_usage(line: bytes) -> dict | None:
    """The usage in a whole answer or in one line of a stream."""
    try:
        return json.loads(line.removeprefix(b"data:")).get("usage")
    except (ValueError, AttributeError):
        return None


def dollars(usage: dict) -> float:
    if "cost_in_usd_ticks" in usage:
        return usage["cost_in_usd_ticks"] / 10**10
    tokens_out = usage.get("total_tokens", 0) - usage.get("prompt_tokens", 0)  # with reasoning
    return cost(usage.get("prompt_tokens", 0), tokens_out)


def start_relay(key: str, budget: float, api: str = API) -> ThreadingHTTPServer:
    relay = ThreadingHTTPServer(("127.0.0.1", 0), Relay)
    relay.key, relay.api, relay.left, relay.lock = key, api, budget, threading.Lock()
    relay.requests = relay.refused = relay.tokens_in = relay.tokens_out = 0
    relay.messages = []
    threading.Thread(target=relay.serve_forever, daemon=True).start()
    return relay


def steps(messages: list[dict]) -> list[str]:
    """What Grok did: the tools it used, with what it passed to them."""
    calls = [call["function"] for m in messages for call in m.get("tool_calls") or []]
    return [f"{call['name']} {call['arguments']}"[:2000] for call in calls]


def run_case(case: dict, folder: Path, relay: ThreadingHTTPServer, settings: dict) -> dict:
    repo = folder / case["name"]
    env = os.environ | settings

    def sh(command: str | list[str], **more) -> subprocess.CompletedProcess:
        return subprocess.run(
            command, shell=isinstance(command, str), cwd=repo, env=env, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **more,
        )  # fmt: skip

    subprocess.run(["git", "clone", "--quiet", case["repo"], str(repo)], check=True)
    sh(["git", "checkout", "--quiet", case["commit"]], check=True)
    sh(case["prepare"], check=True)
    test = case["test"].replace("$REPO", str(repo))
    prompt = f"/revertest HEAD~1\n\nThe tests run with: {test}"
    if "link" in case:
        prompt += f"\nThey need the folder {case['link']}."
    before = relay.left, relay.requests, relay.tokens_in, relay.tokens_out
    # Nothing that Grok Build starts can become root, and look for the key that way.
    grok = ["setpriv", "--no-new-privs", "--", "grok", "-p", prompt, "-m", "live", "--yolo"]
    try:
        done = sh([*grok, "--max-turns", str(TURNS)], timeout=MINUTES * 60)
        answer, code = done.stdout, done.returncode
    except subprocess.TimeoutExpired as error:
        answer, code = (error.stdout or b"").decode(), "timeout"

    sh("git add --all --intent-to-add")
    changed = sh("git diff --name-only").stdout.split()
    check = [*REVERTEST, "check", "HEAD~1", "--uncommitted", "--test", test]
    check += ["--only", case["part"], "--json", str(folder / f"{case['name']}.json")]
    check += ["--link", case["link"]] if "link" in case else []
    log = sh(check).stdout
    try:
        report = json.loads((folder / f"{case['name']}.json").read_text())
        verdict = report["results"][0]["verdict"]
    except (OSError, IndexError):
        verdict = "the check did not work"
    return {key: case[key] for key in ("name", "repo", "commit", "part", "expect", "why")} | {
        "prompt": prompt,
        "verdict": verdict,
        "code_changed": [path for path in changed if not is_test(path)],
        "exit_code": code,
        "dollars": round(before[0] - relay.left, 6),
        "requests": relay.requests - before[1],
        "tokens_in": relay.tokens_in - before[2],
        "tokens_out": relay.tokens_out - before[3],
        "steps": steps(relay.messages),
        "answer": answer,
        "diff": sh("git diff").stdout,
        "check": log,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="+", help="cases from cases.json")
    parser.add_argument("--budget", type=float, default=1.00, help="in US dollars (default: 1)")
    parser.add_argument("--out", type=Path, default=Path("skill-results"))
    parser.add_argument("--api", default=API)
    args = parser.parse_args()
    key = sys.stdin.readline().strip()
    folder = args.out.resolve()
    folder.mkdir(parents=True)
    # Outside this repository, because installing the plugin copies all of it to there.
    home = Path(tempfile.mkdtemp())
    settings = {"GROK_HOME": str(home), "NO_PROXY": "127.0.0.1"}

    relay = start_relay(key, args.budget, args.api)
    (home / "config.toml").write_text(
        f'[models]\ndefault = "live"\n\n[model.live]\nmodel = "{MODEL}"\napi_key = "none"\n'
        f'base_url = "http://127.0.0.1:{relay.server_port}/v1"\n'
    )
    install = ["grok", "plugin", "install", str(HERE.parent), "--trust"]
    subprocess.run(install, env=os.environ | settings, check=True)

    results = []
    for case in json.loads((HERE / "cases.json").read_text()):
        if case["name"] in args.names:
            results.append(run_case(case, folder, relay, settings))
            (folder / "results.json").write_text(json.dumps(results, indent=2) + "\n")
            print(f"{case['name']}: {results[-1]['verdict']}, ${results[-1]['dollars']:.3f}")
    print(f"Requests turned down because of the budget: {relay.refused}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
