const DATA = {
 "commits": [
  {
   "name": "mux",
   "url": "https://github.com/gorilla/mux/commit/10f71ea",
   "about": "mux gets five new methods for metadata on routes. Four of them are tested.",
   "summary": "4 of 7 probed changes are noticed by the tests (1 unnoticed, 2 inconclusive).",
   "parts": [
    {
     "path": "mux.go",
     "lines": "27-28",
     "verdict": "inconclusive",
     "diff": "+\t// ErrMetadataKeyNotFound is returned when the specified metadata key is not present in the map\n+\tErrMetadataKeyNotFound = errors.New(\"key not found in metadata\")"
    },
    {
     "path": "route.go",
     "lines": "27-29",
     "verdict": "inconclusive",
     "diff": "+\t// The meta data associated with this route\n+\tmetadata map[any]any\n+\n+// MetaData -------------------------------------------------------------------\n+\n+// Metadata is used to set metadata on a route\n+func (r *Route) Metadata(key any, value any) *Route {\n+\tif r.metadata == nil {\n+\t\tr.metadata = make(map[any]any)\n+\t}\n+\n+\tr.metadata[key] = value\n+\treturn r\n+}\n... 32 more lines"
    },
    {
     "path": "route.go",
     "lines": "134-141",
     "verdict": "noticed",
     "diff": "+func (r *Route) Metadata(key any, value any) *Route {\n+\tif r.metadata == nil {\n+\t\tr.metadata = make(map[any]any)\n+\t}\n+\n+\tr.metadata[key] = value\n+\treturn r\n+}"
    },
    {
     "path": "route.go",
     "lines": "144-146",
     "verdict": "noticed",
     "diff": "+func (r *Route) GetMetadata() map[any]any {\n+\treturn r.metadata\n+}"
    },
    {
     "path": "route.go",
     "lines": "149-152",
     "verdict": "unnoticed",
     "test": {
      "path": "route_metadata_contains_test.go",
      "code": "package mux\n\nimport \"testing\"\n\nfunc TestRouteMetadataContains(t *testing.T) {\n\troute := NewRouter().NewRoute().Metadata(\"key\", \"value\")\n\n\tif !route.MetadataContains(\"key\") {\n\t\tt.Fatal(\"expected metadata to contain key\")\n\t}\n\tif route.MetadataContains(\"missing\") {\n\t\tt.Fatal(\"expected metadata not to contain missing key\")\n\t}\n}"
     },
     "diff": "+func (r *Route) MetadataContains(key any) bool {\n+\t_, ok := r.metadata[key]\n+\treturn ok\n+}"
    },
    {
     "path": "route.go",
     "lines": "155-162",
     "verdict": "noticed",
     "diff": "+func (r *Route) GetMetadataValue(key any) (any, error) {\n+\tvalue, ok := r.metadata[key]\n+\tif !ok {\n+\t\treturn nil, ErrMetadataKeyNotFound\n+\t}\n+\n+\treturn value, nil\n+}"
    },
    {
     "path": "route.go",
     "lines": "165-172",
     "verdict": "noticed",
     "diff": "+func (r *Route) GetMetadataValueOr(key any, fallbackValue any) any {\n+\tvalue, ok := r.metadata[key]\n+\tif !ok {\n+\t\treturn fallbackValue\n+\t}\n+\n+\treturn value\n+}"
    }
   ]
  },
  {
   "name": "xAI SDK",
   "url": "https://github.com/xai-org/xai-sdk-ts/commit/c3f6966",
   "about": "xAI's own TypeScript SDK gets a client for realtime voice. The tests are thorough: they notice 35 of its 38 parts. Here are five of them. The one that nothing checks keeps a timer from holding the program open.",
   "summary": "35 of 38 probed changes are noticed by the tests (3 unnoticed).",
   "parts": [
    {
     "path": "src/realtime.ts",
     "lines": "107-109",
     "verdict": "unnoticed",
     "test": {
      "path": "test/realtime-connect-timeout.test.ts",
      "code": "import { afterEach, describe, expect, it, vi } from \"vitest\";\nimport { connectRealtime, type RealtimeWebSocketConstructor } from \"../src/index.js\";\n\nclass HangingWebSocket {\n  readyState = 0;\n  binaryType = \"blob\";\n\n  constructor(\n    readonly url: string,\n    readonly init?: unknown,\n  ) {}\n\n  addEventListener(): void {}\n\n  removeEventListener(): void {}\n\n  send(): void {}\n\n  close(): void {\n    this.readyState = 3;\n  }\n}\n\ndescribe(\"realtime connect timeout\", () => {\n  afterEach(() => {\n    vi.useRealTimers();\n    vi.restoreAllMocks();\n  });\n\n  it(\"does not keep the event loop alive while the socket is still connecting\", async () => {\n    const captured: Array<ReturnType<typeof setTimeout>> = [];\n    const realSetTimeout = globalThis.setTimeout;\n    vi.spyOn(globalThis, \"setTimeout\").mockImplementation((...args: Parameters<typeof setTimeout>) => {\n      const timer = realSetTimeout(...args);\n      captured.push(timer);\n      return timer;\n    });\n\n    const controller = new AbortController();\n    let pending: Promise<unknown> = Promise.resolve();\n    try {\n      pending = connectRealtime({\n        clientSecret: \"ephemeral-secret\",\n        timeout: 60_000,\n        signal: controller.signal,\n        WebSocket: HangingWebSocket as unknown as RealtimeWebSocketConstructor,\n      });\n      pending.catch(() => {});\n\n      expect(captured).toHaveLength(1);\n      expect(captured[0]!.hasRef()).toBe(false);\n    } finally {\n      controller.abort();\n      for (const timer of captured) clearTimeout(timer);\n      vi.restoreAllMocks();\n      await pending.catch(() => {});\n    }\n  });\n});"
     },
     "diff": "+function unrefTimer(timer: ReturnType<typeof setTimeout> | null | undefined): void {\n+  (timer as { unref?: () => void } | null | undefined)?.unref?.();\n+}"
    },
    {
     "path": "src/realtime.ts",
     "lines": "111-113",
     "verdict": "noticed",
     "diff": "+function attachClientRequestId<T>(err: T, clientRequestId: string | null): T {\n+  return clientRequestId !== null ? withClientRequestId(err, clientRequestId) : err;\n+}"
    },
    {
     "path": "src/realtime.ts",
     "lines": "163-167",
     "verdict": "noticed",
     "diff": "+function nonEmptyMessage(value: unknown): string | null {\n+  if (typeof value !== \"string\") return null;\n+  const trimmed = value.trim();\n+  return trimmed.length > 0 ? trimmed : null;\n+}"
    },
    {
     "path": "src/realtime.ts",
     "lines": "184-193",
     "verdict": "noticed",
     "diff": "+function closeInfoFromEvent(event: unknown): RealtimeCloseInfo {\n+  if (isRecord(event)) {\n+    return {\n+      code: typeof event.code === \"number\" ? event.code : 1005,\n+      reason: typeof event.reason === \"string\" ? event.reason : \"\",\n+      wasClean: typeof event.wasClean === \"boolean\" ? event.wasClean : false,\n+    };\n+  }\n+  return { code: 1005, reason: \"\", wasClean: false };\n+}"
    },
    {
     "path": "src/realtime.ts",
     "lines": "340-342",
     "verdict": "noticed",
     "diff": "+  get isOpen(): boolean {\n+    return !this.#isClosed && this.#ws.readyState === WS_OPEN;\n+  }"
    }
   ]
  },
  {
   "name": "structlog",
   "url": "https://github.com/hynek/structlog/commit/ba04ac2",
   "about": "structlog makes async log calls report the thread that they came from. The fix is in several methods, and the tests do not cover all of them.",
   "summary": "11 of 18 probed changes are noticed by the tests (6 unnoticed, 1 inconclusive).",
   "parts": [
    {
     "path": "src/structlog/_native.py",
     "lines": "16",
     "verdict": "noticed",
     "diff": "+import threading\n+    # Capture thread-specific info before handing off to the executor.\n+    thread_token = _ASYNC_CALLING_THREAD.set(\n+        (threading.get_ident(), threading.current_thread().name)\n+    )\n+        _ASYNC_CALLING_THREAD.reset(thread_token)\n+            # Capture thread-specific info before handing off to the executor.\n+            thread_token = _ASYNC_CALLING_THREAD.set(\n+                (threading.get_ident(), threading.current_thread().name)\n+            )\n+                _ASYNC_CALLING_THREAD.reset(thread_token)\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n... 3 more lines"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "32",
     "verdict": "noticed",
     "diff": "-from .contextvars import _ASYNC_CALLING_STACK\n+from .contextvars import _ASYNC_CALLING_STACK, _ASYNC_CALLING_THREAD\n+    # Capture thread-specific info before handing off to the executor.\n+    thread_token = _ASYNC_CALLING_THREAD.set(\n+        (threading.get_ident(), threading.current_thread().name)\n+    )\n+        _ASYNC_CALLING_THREAD.reset(thread_token)\n+            # Capture thread-specific info before handing off to the executor.\n+            thread_token = _ASYNC_CALLING_THREAD.set(\n+                (threading.get_ident(), threading.current_thread().name)\n+            )\n+                _ASYNC_CALLING_THREAD.reset(thread_token)\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n... 4 more lines"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "64-67",
     "verdict": "unnoticed",
     "test": {
      "path": "tests/test_aexception_calling_thread.py",
      "code": "# SPDX-License-Identifier: MIT OR Apache-2.0\n# This file is dual licensed under the terms of the Apache License, Version\n# 2.0, and the MIT License.  See the LICENSE file in the root of this\n# repository for complete details.\n\nimport logging\nimport threading\n\nfrom structlog import make_filtering_bound_logger\nfrom structlog.processors import CallsiteParameter, CallsiteParameterAdder\n\n\nasync def test_aexception_reports_calling_thread(cl):\n    \"\"\"\n    aexception reports the calling thread, not the executor thread.\n    \"\"\"\n    bl = make_filtering_bound_logger(logging.INFO)(\n        cl,\n        [\n            CallsiteParameterAdder(\n                [CallsiteParameter.THREAD, CallsiteParameter.THREAD_NAME]\n            )\n        ],\n        {},\n    )\n\n    await bl.aexception(\"boom\")\n\n    event = cl.calls[0][2]\n\n    assert threading.get_ident() == event[\"thread\"]\n    assert threading.current_thread().name == event[\"thread_name\"]"
     },
     "diff": "+    # Capture thread-specific info before handing off to the executor.\n+    thread_token = _ASYNC_CALLING_THREAD.set(\n+        (threading.get_ident(), threading.current_thread().name)\n+    )\n+        _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "78",
     "verdict": "unnoticed",
     "diff": "+        _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "183-186",
     "verdict": "noticed",
     "diff": "+            # Capture thread-specific info before handing off to the executor.\n+            thread_token = _ASYNC_CALLING_THREAD.set(\n+                (threading.get_ident(), threading.current_thread().name)\n+            )"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "199",
     "verdict": "unnoticed",
     "diff": "+                _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "227-230",
     "verdict": "noticed",
     "diff": "+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )"
    },
    {
     "path": "src/structlog/_native.py",
     "lines": "243-244",
     "verdict": "unnoticed",
     "diff": "+            _ASYNC_CALLING_THREAD.reset(thread_token)\n+"
    },
    {
     "path": "src/structlog/contextvars.py",
     "lines": "41-46",
     "verdict": "inconclusive",
     "diff": "+# Stores thread info captured at async call time.\n+# Value is a tuple of (thread_id: int, thread_name: str)\n+_ASYNC_CALLING_THREAD: contextvars.ContextVar[tuple[int, str]] = (\n+    contextvars.ContextVar(\"_ASYNC_CALLING_THREAD\")\n+)\n+"
    },
    {
     "path": "src/structlog/processors.py",
     "lines": "39",
     "verdict": "noticed",
     "diff": "+from .contextvars import _ASYNC_CALLING_THREAD\n-    return threading.get_ident()\n+    thread_info = _ASYNC_CALLING_THREAD.get(None)\n+    if thread_info is None:\n+        return threading.get_ident()\n+\n+    return thread_info[0]\n-    return threading.current_thread().name\n+    thread_info = _ASYNC_CALLING_THREAD.get(None)\n+    if thread_info is None:\n+        return threading.current_thread().name\n+\n+    return thread_info[1]"
    },
    {
     "path": "src/structlog/processors.py",
     "lines": "787-791",
     "verdict": "noticed",
     "diff": "-    return threading.get_ident()\n+    thread_info = _ASYNC_CALLING_THREAD.get(None)\n+    if thread_info is None:\n+        return threading.get_ident()\n+\n+    return thread_info[0]"
    },
    {
     "path": "src/structlog/processors.py",
     "lines": "795-799",
     "verdict": "noticed",
     "diff": "-    return threading.current_thread().name\n+    thread_info = _ASYNC_CALLING_THREAD.get(None)\n+    if thread_info is None:\n+        return threading.current_thread().name\n+\n+    return thread_info[1]"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "19",
     "verdict": "noticed",
     "diff": "+import threading\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )\n+            _ASYNC_CALLING_THREAD.reset(thread_token)\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )\n+            _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "37-41",
     "verdict": "noticed",
     "diff": "-from .contextvars import _ASYNC_CALLING_STACK, merge_contextvars\n+from .contextvars import (\n+    _ASYNC_CALLING_STACK,\n+    _ASYNC_CALLING_THREAD,\n+    merge_contextvars,\n+)\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )\n+            _ASYNC_CALLING_THREAD.reset(thread_token)\n+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n... 2 more lines"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "432-435",
     "verdict": "noticed",
     "diff": "+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )\n+            _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "446",
     "verdict": "unnoticed",
     "diff": "+            _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "645-648",
     "verdict": "noticed",
     "diff": "+        # Capture thread-specific info before handing off to the executor.\n+        thread_token = _ASYNC_CALLING_THREAD.set(\n+            (threading.get_ident(), threading.current_thread().name)\n+        )\n+            _ASYNC_CALLING_THREAD.reset(thread_token)"
    },
    {
     "path": "src/structlog/stdlib.py",
     "lines": "659",
     "verdict": "unnoticed",
     "diff": "+            _ASYNC_CALLING_THREAD.reset(thread_token)"
    }
   ]
  },
  {
   "name": "tenacity",
   "url": "https://github.com/jd/tenacity/commit/b6201ec",
   "about": "tenacity fixes how it waits, in its normal and its async code. One of them has a test.",
   "summary": "3 of 4 probed changes are noticed by the tests (1 unnoticed).",
   "parts": [
    {
     "path": "tenacity/__init__.py",
     "lines": "190-196",
     "verdict": "noticed",
     "diff": "+def _is_no_wait(wait: object) -> bool:\n+    # `wait` is annotated as a strategy, but untyped callers legitimately\n+    # pass `None` or `0` to mean \"no wait\", and `sum([])` over an empty list\n+    # of strategies yields the int 0. Match those values explicitly rather\n+    # than by truthiness, so a callable strategy that happens to be falsy is\n+    # still called.\n+    return wait is None or wait == 0"
    },
    {
     "path": "tenacity/__init__.py",
     "lines": "276",
     "verdict": "noticed",
     "diff": "-        self.wait = wait\n+        self.wait = wait_none() if _is_no_wait(wait) else wait"
    },
    {
     "path": "tenacity/__init__.py",
     "lines": "430",
     "verdict": "noticed",
     "diff": "-        # `wait` is annotated as always set, so a type checker sees this guard\n-        # as always true -- but untyped callers legitimately pass `None` or `0`\n-        # to mean \"no wait\", and `sum([])` over an empty list of strategies\n-        # yields the int 0. Keep honouring those.\n-        if not self.wait:  # type: ignore[truthy-bool]\n-            retry_state.upcoming_sleep = 0.0\n-        else:\n-            retry_state.upcoming_sleep = self.wait(retry_state)\n+        retry_state.upcoming_sleep = self.wait(retry_state)"
    },
    {
     "path": "tenacity/asyncio/__init__.py",
     "lines": "155-157",
     "verdict": "unnoticed",
     "test": {
      "path": "tests/test_async_falsy_wait.py",
      "code": "import asyncio\nimport unittest\n\nfrom tenacity import RetryError, stop_after_attempt\nfrom tenacity.asyncio import AsyncRetrying\n\n\nclass _FalsyWait:\n    \"\"\"Wait strategy that is falsy but still returns a delay.\"\"\"\n\n    def __bool__(self) -> bool:\n        return False\n\n    def __call__(self, retry_state: object) -> float:\n        return 3.0\n\n\nclass TestAsyncFalsyWait(unittest.TestCase):\n    def test_falsy_wait_is_called(self) -> None:\n        \"\"\"A falsy wait callable must still supply the sleep duration.\"\"\"\n        observed: list[float] = []\n\n        def before_sleep(retry_state: object) -> None:\n            observed.append(retry_state.upcoming_sleep)\n\n        async def no_sleep(_delay: object) -> None:\n            return None\n\n        async def always_fail() -> None:\n            raise RuntimeError(\"fail\")\n\n        async def run() -> None:\n            retrying = AsyncRetrying(\n                wait=_FalsyWait(),\n                stop=stop_after_attempt(2),\n                before_sleep=before_sleep,\n                sleep=no_sleep,\n            )\n            with self.assertRaises(RetryError):\n                await retrying(always_fail)\n\n        asyncio.run(run())\n        self.assertEqual([3.0], observed)"
     },
     "diff": "-        # See BaseRetrying._run_wait: falsy `wait` values mean \"no wait\" and\n-        # reach us from untyped callers.\n-        if not self.wait:  # type: ignore[truthy-bool]\n-            retry_state.upcoming_sleep = 0.0\n-        else:\n-            retry_state.upcoming_sleep = await _utils.wrap_to_async_func(self.wait)(\n-                retry_state\n-            )\n+        retry_state.upcoming_sleep = await _utils.wrap_to_async_func(self.wait)(\n+            retry_state\n+        )"
    }
   ]
  }
 ],
 "live": {
  "rows": [
   {
    "repo": "https://github.com/hynek/structlog",
    "commit": "ba04ac2",
    "part": "src/structlog/_native.py:64-67",
    "why": "The thread fix in ainfo() is tested. The same fix in aexception() is not.",
    "expect": "test",
    "status": "proven",
    "rejected": 1
   },
   {
    "repo": "https://github.com/jd/tenacity",
    "commit": "b6201ec",
    "part": "tenacity/asyncio/__init__.py:155-157",
    "why": "A wait strategy that counts as false works in normal code, and has a test there. The async copy has none.",
    "expect": "test",
    "status": "proven",
    "rejected": 2
   },
   {
    "repo": "https://github.com/mahmoud/boltons",
    "commit": "8a49b74",
    "part": "boltons/urlutils.py:1229",
    "why": "The same line was fixed in two copies of a class, and only one copy has a test.",
    "expect": "test",
    "status": "not testable",
    "rejected": 0
   },
   {
    "repo": "https://github.com/gorilla/mux",
    "commit": "10f71ea",
    "part": "route.go:149-152",
    "why": "One of five new methods has no test.",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   },
   {
    "repo": "https://github.com/gorilla/mux",
    "commit": "fe14465",
    "part": "mux.go:293-296",
    "why": "The new option is tested by setting the field. The method that users call is not.",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   },
   {
    "repo": "https://github.com/fastify/fastify",
    "commit": "8232814",
    "part": "lib/reply.js:400",
    "why": "One of several places that now tidy up a content type before they look up its schema.",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   },
   {
    "repo": "https://github.com/bitflags/bitflags",
    "commit": "80f2193",
    "part": "src/lib.rs:615-616",
    "why": "The new method is in both forms of the bitflags! macro. The tests use one of them.",
    "expect": "test",
    "status": "proven",
    "rejected": 1
   },
   {
    "repo": "https://github.com/rust-lang/log",
    "commit": "0d71d3c",
    "part": "src/kv/key.rs:117-119",
    "why": "The new ordering of keys has no test, and cmp() right next to it was still wrong in this commit.",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   },
   {
    "repo": "https://github.com/jd/tenacity",
    "commit": "26f719d",
    "part": "tenacity/asyncio/__init__.py:124 (deleted lines)",
    "why": "Removes a variable that nothing used.",
    "expect": "not testable",
    "status": "gave up",
    "rejected": 3
   },
   {
    "repo": "https://github.com/mahmoud/boltons",
    "commit": "922e7b2",
    "part": "boltons/fileutils.py:533 (deleted lines)",
    "why": "Removes a variable that nothing used.",
    "expect": "not testable",
    "status": "not testable",
    "rejected": 0
   },
   {
    "repo": "https://github.com/spf13/cobra",
    "commit": "4af7b64",
    "part": "completions.go:378",
    "why": "The same condition, written in another way.",
    "expect": "not testable",
    "status": "not testable",
    "rejected": 0
   },
   {
    "repo": "https://github.com/dtolnay/itoa",
    "commit": "cbdcfb6",
    "part": "src/lib.rs:176",
    "why": "Skips a bounds check. It is faster, and does the same.",
    "expect": "not testable",
    "status": "not testable",
    "rejected": 0
   },
   {
    "repo": "https://github.com/xai-org/xai-sdk-ts",
    "commit": "c3f6966",
    "part": "src/realtime.ts:107-109",
    "why": "A timer must not keep the program running. That is tested for requests, but not for the realtime connection.",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   },
   {
    "repo": "https://github.com/xai-org/xai-sdk-python",
    "commit": "dbe16ef",
    "part": "src/xai_sdk/sync/video.py:233-235",
    "why": "Videos can have a last frame and keyframes. That is tested for generate() and prepare(), but not for start().",
    "expect": "test",
    "status": "proven",
    "rejected": 0
   }
  ]
 }
};
