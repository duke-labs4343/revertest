"""A small client for the xAI Responses API, using only the standard library.

API reference: https://docs.grok.com/developers/rest-api-reference/inference/responses
Structured outputs: https://docs.grok.com/developers/model-capabilities/text/structured-outputs
"""

from __future__ import annotations

import http.client
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

DEFAULT_BASE_URL = "https://api.grok.com/v1"
DEFAULT_MODEL = "grok-4.7"
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
TICKS_PER_DOLLAR = 10**10
LAST_EVENTS = {"response.completed", "response.incomplete", "response.failed"}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class GrokError(RuntimeError):
    pass


@dataclass
class Usage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    dollars: float = 0.0  # as the API reports it


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would resend the API key to wherever it points."""

    def redirect_request(self, *args, **kwargs):
        return None


class _Connection(http.client.HTTPSConnection):
    """Grok can be quiet for minutes while it thinks. Keepalives tell a quiet connection from a dead
    one, and stop networks from dropping it.
    """

    def connect(self) -> None:
        super().connect()
        keep_alive(self.sock)


def keep_alive(sock: socket.socket) -> None:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    # Seconds of silence before the first one, and between them. macOS has its own name for it.
    idle = getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None)
    for option in (idle, getattr(socket, "TCP_KEEPINTVL", None)):
        if option is not None:
            sock.setsockopt(socket.IPPROTO_TCP, option, 60)


class _KeepAlive(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_Connection, request, context=self._context)


@dataclass
class GrokClient:
    api_key: str = field(repr=False)
    model: str = DEFAULT_MODEL
    effort: str | None = None
    # In dollars. Checked before each request, so the last one can go over it. The API has no limit
    # for one request: max_output_tokens does not count reasoning, which is most of the cost.
    budget: float | None = None
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 1200.0  # the longest silence, in seconds
    attempts: int = 4
    sleep: Callable[[float], None] = time.sleep
    usage: Usage = field(default_factory=Usage)

    def __post_init__(self) -> None:
        url = urllib.parse.urlsplit(self.base_url)
        if url.scheme != "https" and url.hostname not in LOOPBACK:
            raise GrokError(f"refusing to send an API key to {self.base_url} without https")
        handlers: list[urllib.request.BaseHandler] = [_NoRedirects(), _KeepAlive()]
        if url.hostname in LOOPBACK:
            handlers.append(urllib.request.ProxyHandler({}))
        self._opener = urllib.request.build_opener(*handlers)

    @classmethod
    def from_environment(
        cls,
        model: str | None = None,
        effort: str | None = None,
        budget: float | None = None,
    ) -> GrokClient:
        api_key = os.environ.get("XAI_API_KEY", "").strip()
        if not api_key:
            raise GrokError("XAI_API_KEY is not set. Create a key at https://console.x.ai")
        return cls(
            api_key=api_key,
            model=model or DEFAULT_MODEL,
            effort=effort,
            budget=budget,
            base_url=os.environ.get("XAI_BASE_URL") or DEFAULT_BASE_URL,
        )

    def request_body(self, messages: list[dict], name: str, schema: dict) -> dict:
        body: dict = {
            "model": self.model,
            "input": messages,
            "store": False,
            "stream": True,  # a plain request can time out while Grok thinks
            "text": {
                "format": {"type": "json_schema", "name": name, "schema": schema, "strict": True}
            },
        }
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        return body

    def ask(self, messages: list[dict], name: str, schema: dict) -> dict:
        """Send a conversation and return the answer, which follows `schema`."""
        if self.budget is not None and self.usage.dollars >= self.budget:
            raise GrokError(f"the budget is spent (${self.usage.dollars:.2f})")
        response = self._post("/responses", self.request_body(messages, name, schema))
        usage = response.get("usage") or {}
        self.usage.requests += 1
        self.usage.input_tokens += usage.get("input_tokens") or 0
        self.usage.output_tokens += usage.get("output_tokens") or 0
        self.usage.dollars += (usage.get("cost_in_usd_ticks") or 0) / TICKS_PER_DOLLAR
        try:
            answer = json.loads(output_text(response))
        except json.JSONDecodeError as error:
            raise GrokError(f"the answer is not valid JSON: {error}") from None
        if not isinstance(answer, dict):
            raise GrokError("the answer is not a JSON object")
        return answer

    def _post(self, path: str, body: dict) -> dict:
        request = urllib.request.Request(
            self.base_url.rstrip("/") + path,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "revertest",
            },
        )
        for attempt in range(1, self.attempts + 1):
            wait = float(2**attempt)
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    return _final_response(response)
            except urllib.error.HTTPError as error:
                detail = error.read(2000).decode(errors="replace").strip()
                problem = f"HTTP {error.code}: {detail or error.reason}"
                if error.code not in RETRY_STATUSES:
                    raise GrokError(problem) from None
                wait = _retry_after(error.headers.get("Retry-After")) or wait
            except TimeoutError:
                # Grok may still have worked on it, and charged for it. Asking again could too.
                raise GrokError(f"Grok sent nothing for {self.timeout:.0f} seconds") from None
            except (urllib.error.URLError, ConnectionError) as error:
                problem = str(getattr(error, "reason", error))
            if attempt < self.attempts:
                self.sleep(min(wait, 60.0))
        raise GrokError(f"gave up after {self.attempts} attempts. {problem}")


def _final_response(stream: http.client.HTTPResponse) -> dict:
    """Read the events up to the last one, which holds the whole response."""
    try:
        for line in stream:
            if line.startswith(b"data: {"):
                event = json.loads(line.removeprefix(b"data: "))
                if event.get("type") in LAST_EVENTS:
                    return event["response"]
                if event.get("type") == "error":
                    raise GrokError(f"the API reported an error: {event.get('message')}")
    except (ConnectionError, http.client.HTTPException, json.JSONDecodeError):
        pass  # not asked again, for the same reason as after a timeout
    raise GrokError("the answer broke off")


def _retry_after(value: str | None) -> float | None:
    try:
        return max(0.0, float(value)) if value else None
    except ValueError:  # an HTTP date; the default wait will do
        return None


def output_text(response: dict) -> str:
    """Collect the text of the assistant's message, which may follow reasoning items."""
    if response.get("status") not in (None, "completed"):
        details = response.get("incomplete_details") or response.get("error") or ""
        raise GrokError(f"the response is {response['status']} {details}".strip())
    texts = []
    for item in response.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") == "refusal":
                raise GrokError(f"Grok declined: {part.get('refusal')}")
            if part.get("type") == "output_text":
                texts.append(part["text"])
    if not texts:
        raise GrokError("the response has no text")
    return "".join(texts)
