"""The plugin, in the real Grok Build. A scripted stand-in on this machine plays the model.

This shows that Grok Build installs the plugin, that `/revertest` starts the skill, and that the
commands in it work. It says nothing about how well a real model follows the skill.
Skipped where Grok Build is not installed (npm install -g @xai-official/grok).
"""

import json
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from revertest import demo

PROJECT = Path(__file__).resolve().parent.parent
GROK = shutil.which("grok")
CHECK = 'python3 "{tool}" check HEAD~1 --uncommitted --strict --test "python3 -m unittest"'
pytestmark = pytest.mark.skipif(GROK is None, reason="Grok Build is not installed")


class ScriptedModel(BaseHTTPRequestHandler):
    """Speaks the chat completions API. It checks, writes a weak test, checks, and does better."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        delta, reason = {"role": "assistant", "content": "Done."}, "stop"
        tools = [tool["function"]["name"] for tool in body.get("tools", [])]
        if "run_terminal_command" in tools:  # it also asks for other things, such as a title
            self.server.conversation = body["messages"]
            if self.server.script:
                command = self.server.script.pop(0)
                if "{tool}" in command:
                    skill = json.dumps(body["messages"])
                    command = command.replace(
                        "{tool}", re.search(r'python3 \\+"(/[^"\\]+/bin/revertest)', skill)[1]
                    )
                function = {
                    "name": "run_terminal_command",
                    "arguments": json.dumps({"command": command, "description": "a step"}),
                }
                call = {"index": 0, "type": "function", "function": function}
                call["id"] = f"call_{len(self.server.script)}"
                delta, reason = {"role": "assistant", "tool_calls": [call]}, "tool_calls"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        for part, end in ((delta, None), ({}, reason)):
            chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m"}
            chunk["choices"] = [{"index": 0, "delta": part, "finish_reason": end}]
            self.wfile.write(f"data: {json.dumps(chunk | {'usage': usage})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


@pytest.fixture
def grok(tmp_path, monkeypatch):
    """Run Grok Build with a home folder of its own, so that nobody's settings are touched."""
    home = tmp_path / "home"
    (home / ".grok").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    for name in ("GROK_HOME", "XAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def run(*args, cwd=tmp_path):
        done = subprocess.run([GROK, *args], cwd=cwd, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    run.config = home / ".grok" / "config.toml"
    return run


def test_grok_build_accepts_and_installs_the_plugin(grok):
    assert "Plugin manifest is valid" in grok("plugin", "validate", str(PROJECT))
    grok("plugin", "install", str(PROJECT), "--trust")
    assert re.search(r"revertest\s+plugin: revertest", grok("inspect"))


def test_skill_finds_a_gap_and_proves_the_new_test(grok, tmp_path):
    shop = demo.make_repo(tmp_path)
    again = CHECK + ' --only "shop.py:15-19"'
    weak, good = (f"cat > {t.path} <<'EOF'\n{t.code}EOF" for t in demo.CANNED_TESTS)
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.script = [CHECK, weak, again, good, again]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        grok("plugin", "install", str(PROJECT), "--trust")
        with grok.config.open("a") as config:
            config.write(
                '\n[models]\ndefault = "scripted"\n\n[model.scripted]\nmodel = "scripted"\n'
                f'base_url = "http://127.0.0.1:{server.server_port}/v1"\napi_key = "none"\n'
            )
        answer = grok("-p", "/revertest HEAD~1", "-m", "scripted", "--yolo", cwd=shop)
    finally:
        server.shutdown()
        server.server_close()

    assert "Done." in answer
    results = [str(m["content"]) for m in server.conversation if m["role"] == "tool"]
    assert len(results) == 5
    assert "3 of 4 probed changes are noticed" in results[0]
    assert "0 of 1 probed changes are noticed" in results[2]
    assert "1 of 1 probed changes are noticed" in results[4]
