"""The parts of the benchmarks that guard the API key and the money."""

import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "bench"))
import skill  # noqa: E402


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, self.headers["Authorization"], body))
        self.send_response(self.server.status)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(self.server.reply)

    def log_message(self, *args):
        pass


@pytest.fixture
def upstream(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    server.seen, server.status = [], 200
    server.reply = (
        b'data: {"choices": []}\n\ndata: {"usage": {"cost_in_usd_ticks": 2000000000}}\n\n'
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(relay):
    request = urllib.request.Request(
        f"http://127.0.0.1:{relay.server_port}/v1/chat/completions",
        json.dumps({"stream": True, "messages": []}).encode(),
        {"Authorization": "Bearer none"},
    )
    return urllib.request.urlopen(request, timeout=10).read()


def test_the_relay_adds_the_key_and_stops_at_the_budget(upstream):
    relay = skill.start_relay("secret", 0.60, f"http://127.0.0.1:{upstream.server_port}/v1")
    assert ask(relay) == upstream.reply
    ask(relay)
    with pytest.raises(urllib.error.HTTPError) as error:  # 20 cents are left, and it may cost 24
        ask(relay)
    assert error.value.code == 402
    assert [(path, key) for path, key, _ in upstream.seen] == [
        ("/v1/chat/completions", "Bearer secret")
    ] * 2
    assert upstream.seen[0][2]["stream_options"] == {"include_usage": True}
    assert (relay.requests, relay.refused, round(relay.left, 6)) == (2, 1, 0.2)


def test_an_answer_without_a_price_counts_in_full(upstream):
    upstream.reply = b"data: {}\n\n"
    relay = skill.start_relay("secret", 0.40, f"http://127.0.0.1:{upstream.server_port}/v1")
    ask(relay)
    with pytest.raises(urllib.error.HTTPError):
        ask(relay)
    assert len(upstream.seen) == 1


def test_the_price_is_read_even_if_grok_build_hangs_up(upstream):
    upstream.reply = b"data: {}\n\n" * 200_000 + upstream.reply
    relay = skill.start_relay("secret", 0.60, f"http://127.0.0.1:{upstream.server_port}/v1")
    with socket.create_connection(("127.0.0.1", relay.server_port)) as sock:
        sock.sendall(b"POST /v1/x HTTP/1.0\r\nContent-Length: 2\r\n\r\n{}")
        sock.recv(100)
    for _ in range(100):
        if relay.requests:
            break
        time.sleep(0.1)
    assert (relay.requests, round(relay.left, 6)) == (1, 0.4)
