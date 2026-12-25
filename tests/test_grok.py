import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from revertest.grok import GrokClient, GrokError, keep_alive, output_text

SCHEMA = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]}
MESSAGES = [{"role": "user", "content": "hi"}]


def reply(text, **extra):
    """A response in the shape that the API reference documents, with a reasoning item first."""
    return {
        "object": "response",
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": [{"type": "summary_text", "text": "thinking"}]},
            {
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            },
        ],
        "usage": {
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
            "cost_in_usd_ticks": 3_200_000,
        },
        **extra,
    }


@pytest.fixture
def server():
    """A stand-in for the xAI API on this machine. It answers from a list and records requests."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.requests.append((self.path, dict(self.headers), body))
            self.server.before_answer()
            status, headers, payload = self.server.answers.pop(0)
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(data))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.handle_error = lambda *args: None  # a client that hangs up, in the timeout test
    server.requests, server.answers, server.before_answer = [], [], lambda: None
    server.url = f"http://127.0.0.1:{server.server_port}/v1"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(server):
    waits = []
    client = GrokClient("test-key", base_url=server.url, effort="low", sleep=waits.append)
    client.waits = waits
    return client


def test_request_and_answer(server, client):
    server.answers = [(200, {}, reply('{"a": 1}'))]
    assert client.ask(MESSAGES, "thing", SCHEMA) == {"a": 1}
    path, headers, body = server.requests[0]
    assert path == "/v1/responses"
    assert headers["Authorization"] == "Bearer test-key"
    assert body == {
        "model": "grok-4.7",
        "input": MESSAGES,
        "store": False,
        "reasoning": {"effort": "low"},
        "text": {
            "format": {"type": "json_schema", "name": "thing", "schema": SCHEMA, "strict": True}
        },
    }
    assert vars(client.usage) == {
        "requests": 1,
        "input_tokens": 100,
        "output_tokens": 20,
        "dollars": pytest.approx(0.00032),  # 100 tokens at $2 and 20 at $6 a million
    }


def test_rate_limit_is_retried_after_the_requested_wait(server, client):
    server.answers = [
        (429, {"Retry-After": "7"}, {"code": "slow_down"}),
        (503, {}, b"busy"),
        (200, {}, reply('{"a": 2}')),
    ]
    assert client.ask(MESSAGES, "thing", SCHEMA) == {"a": 2}
    assert client.waits == [7.0, 4.0]


def test_gives_up_in_the_end(server, client):
    server.answers = [(500, {}, b"down")] * 4
    with pytest.raises(GrokError, match="gave up after 4 attempts. HTTP 500: down"):
        client.ask(MESSAGES, "thing", SCHEMA)


def test_a_timeout_is_not_retried_because_the_first_try_may_cost_money(server, client):
    client.timeout = 0.2
    release = threading.Event()
    server.before_answer = release.wait
    server.answers = [(200, {}, reply('{"a": 1}'))]
    with pytest.raises(GrokError, match="no answer within"):
        client.ask(MESSAGES, "thing", SCHEMA)
    release.set()
    assert len(server.requests) == 1


def test_silent_connections_are_kept_alive():
    with socket.socket() as sock:
        keep_alive(sock)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
        if hasattr(socket, "TCP_KEEPIDLE"):
            assert sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE) == 60


def test_the_answer_can_be_limited(server):
    client = GrokClient("test-key", base_url=server.url, max_output_tokens=500)
    server.answers = [(200, {}, reply('{"a": 1}'))]
    client.ask(MESSAGES, "thing", SCHEMA)
    assert server.requests[0][2]["max_output_tokens"] == 500


def test_a_bad_request_is_not_retried(server, client):
    server.answers = [(400, {}, {"error": "bad schema"})]
    with pytest.raises(GrokError, match="HTTP 400.*bad schema"):
        client.ask(MESSAGES, "thing", SCHEMA)
    assert len(server.requests) == 1


def test_key_does_not_follow_a_redirect(server, client):
    server.answers = [(302, {"Location": server.url + "/elsewhere"}, b"")]
    with pytest.raises(GrokError, match="HTTP 302"):
        client.ask(MESSAGES, "thing", SCHEMA)
    assert len(server.requests) == 1


def test_key_is_never_sent_without_https():
    with pytest.raises(GrokError, match="without https"):
        GrokClient("test-key", base_url="http://example.com/v1")


def test_key_is_not_printed():
    assert "test-key" not in repr(GrokClient("test-key"))


def test_missing_key(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(GrokError, match="XAI_API_KEY is not set"):
        GrokClient.from_environment()


@pytest.mark.parametrize(
    ("response", "problem"),
    [
        (reply("{}", status="incomplete", incomplete_details={"reason": "x"}), "incomplete"),
        ({"status": "completed", "output": []}, "no text"),
        (
            {"output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]},
            "declined: no",
        ),
    ],
)
def test_unusable_responses(response, problem):
    with pytest.raises(GrokError, match=problem):
        output_text(response)
