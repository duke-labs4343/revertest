# The plugin in Grok Build

The real Grok Build (1.0.116) with `grok-4.7` at medium effort, on 25 December 2026. For each
project it got a commit that was checked out, and this:

```text
/revertest HEAD~1

The tests run with: go test ./...
```

Everything after that was up to Grok. In the end a [script](../bench/skill.py), not Grok, checked
that the gap was closed and that only tests had changed.

| Commit | Not checked before | Closed | Left, with a reason | Code changed | Requests | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| [xai-sdk-ts `c3f6966`](https://github.com/xai-org/xai-sdk-ts/commit/c3f6966) | 4 of 45 parts | 1 | 3 | no | 19 | $0.38 |
| [tenacity `b6201ec`](https://github.com/jd/tenacity/commit/b6201ec) | 1 of 4 parts | 1 | 0 | no | 16 | at most $0.47 |
| [mux `10f71ea`](https://github.com/gorilla/mux/commit/10f71ea) | 1 of 7 parts | 1 | 0 | no | 10 | at most $0.40 |

These were two runs. The [first](https://github.com/duke-labs4343/revertest/actions/runs/51785183912)
did tenacity and mux, and ran out of its budget before xai-sdk-ts. The [second](https://github.com/duke-labs4343/revertest/actions/runs/51785738744)
did that one. In the first run, one small request for each project came back without a price, so it
counts as the most it could have cost.

For tenacity and mux, Grok first checked its new test without `--uncommitted`, asked itself why the
test did not count, and found the reason. revertest says so now.

[plugin-run.json](plugin-run.json) has every step that Grok took.

## xai-sdk-ts `c3f6966`

A new client for realtime voice, about 900 lines of code with thorough tests. Of 45 parts, four were
not checked by any test. Grok sorted them: one is a real gap, and three need no test, for reasons
that hold up. The test it added follows the style of a similar one in the project.

What Grok reported in the end:

> I'll check the change against `HEAD~1` with revertest, then close any test gaps. First I'll see how many parts the diff has.
>
> The diff is large: about 40 probeable parts, mostly the new realtime client. I'll time the test suite, then run revertest with `node_modules` linked.
>
> The suite is about 7 seconds and there are roughly 45 parts. I'll run revertest against `HEAD~1` with `node_modules` linked.
>
> Three parts went unnoticed and the package script never loads under vitest. I'll read those spots and the nearby tests before adding coverage.
>
> The connect-timeout timer is the one gap a caller can see: if it stays referenced, a pending handshake keeps the process alive. I'll pin that with a test in the existing realtime suite.
>
> The unref gap is covered. I'll confirm the voice field lines really have no runtime effect before leaving them.
>
> The connect-timeout timer was the one real gap. A pending realtime handshake now has a test that fails if that timer stays referenced, and revertest marks `src/realtime.ts:107-109` as noticed.
>
> **Closed**
>
> - `unrefTimer()` in `src/realtime.ts` calls `unref()` on the connect timeout. Without that, a handshake that has not opened yet keeps the Node process alive. `test/realtime.test.ts` now asserts `hasRef()` is false while `connectRealtime` is still waiting. Proved with `revertest check HEAD~1 --uncommitted --strict --only "src/realtime.ts:107-109"`.
>
> **Left open**
>
> - `src/resources/voice.ts:108-109` only declares `realtime` and `calls`. The constructor assignments on the next lines are what create those properties, and those lines are already noticed. Dropping the declarations does not change the object or the inferred types.
> - `vitest.config.ts:10` only excludes the types-only file `src/realtime-types.ts` from coverage. That does not change SDK behavior.
> - `scripts/test-package.mjs` is never loaded. Vitest does not run that pack-smoke script; the suite imports `../src`, not an installed package. The new export checks in that script (ESM and CJS `connectRealtime` / `RealtimeConnection`, `voice.realtime.connect`, `voice.calls.hangup`, and the realtime event types) match surfaces the unit tests already exercise.

<details>
<summary>What it changed</summary>

```diff
diff --git a/test/realtime.test.ts b/test/realtime.test.ts
index 62d4657..ba76dd1 100644
--- a/test/realtime.test.ts
+++ b/test/realtime.test.ts
@@ -1058,6 +1058,38 @@ describe("connect failure, abort, and timeout", () => {
     expect(vi.getTimerCount()).toBe(0);
   });
 
+  it("unrefs the connect timeout while the handshake is still pending", async () => {
+    MockWebSocket.autoOpen = false;
+    const timeout = 3_600_000;
+    const timers: Array<NodeJS.Timeout> = [];
+    const realSetTimeout = globalThis.setTimeout;
+    vi.spyOn(globalThis, "setTimeout").mockImplementation(((
+      fn: () => void,
+      ms?: number,
+      ...args: Array<unknown>
+    ) => {
+      const handle = realSetTimeout(fn, ms, ...args) as unknown as NodeJS.Timeout;
+      if (ms === timeout) timers.push(handle);
+      return handle;
+    }) as typeof setTimeout);
+
+    const pending = connectRealtime({
+      clientSecret: "sec",
+      timeout,
+      WebSocket: MockWS,
+    });
+    try {
+      await vi.waitFor(() => expect(timers).toHaveLength(1));
+      expect(timers[0]?.hasRef()).toBe(false);
+    } finally {
+      MockWebSocket.instances[0]?.emitOpen();
+      const conn = await pending.catch(() => undefined);
+      conn?.close();
+      if (conn) await conn.closed;
+      for (const handle of timers) clearTimeout(handle);
+    }
+  });
+
   it("rejects with APIConnectionError when WebSocket errors before open", async () => {
     MockWebSocket.autoOpen = false;
     const pending = connectRealtime({ clientSecret: "sec", WebSocket: MockWS });
```

</details>

## tenacity `b6201ec`

A fix in the normal and in the async code, with a test for the normal one. Of the four parts, one
was not noticed. Grok read the code and the tests around it, added a test next to the existing ones,
and checked that part again.

What Grok reported in the end:

> I'll check which parts of the change since `HEAD~1` the tests actually notice, then close any gaps.
>
> One async path is unnoticed. I'll read that change and the existing tests so I can pin it down.
>
> The async wait path still treats a falsy callable as “no wait,” and nothing asserts the sleep that strategy returns. I’ll add that test.
>
> The async wait path was the only gap. A new test now fails if that path is undone.
>
> `tenacity/asyncio/__init__.py` (`_run_wait`) used to treat any falsy `wait` as “sleep 0” and never call it. The change always calls the strategy. `None` and `0` are already rewritten in `BaseRetrying.__init__`, so the existing async test never reached this branch.
>
> `tests/test_asyncio.py::TestAsyncio::test_wait_falsy_callable_is_called` retries with an empty-list wait strategy that returns `1`, and asserts the recorded sleep is `[1]`.
>
> The other three parts of the commit were already noticed. Nothing was left open. The change is not committed.

<details>
<summary>What it changed</summary>

```diff
diff --git a/tests/test_asyncio.py b/tests/test_asyncio.py
index 21c4e93..3164e34 100644
--- a/tests/test_asyncio.py
+++ b/tests/test_asyncio.py
@@ -96,6 +96,31 @@ class TestAsyncio(unittest.TestCase):
             await retrying(_async_function, thing)
             assert thing.counter == thing.count
 
+    @asynctest
+    async def test_wait_falsy_callable_is_called(self) -> None:
+        # Only None and 0 mean "no wait": a strategy that happens to be falsy
+        # is still called, including on the async path.
+        class EmptyWait(list[int]):
+            def __call__(self, retry_state: RetryCallState) -> float:
+                return 1
+
+        sleeps: list[float] = []
+
+        async def record_sleep(seconds: float) -> None:
+            sleeps.append(seconds)
+
+        async def boom() -> None:
+            raise ZeroDivisionError
+
+        retrying = AsyncRetrying(
+            wait=EmptyWait(),
+            sleep=record_sleep,
+            stop=stop_after_attempt(2),
+            retry_error_callback=lambda rs: None,
+        )
+        await retrying(boom)
+        assert sleeps == [1]
+
     @asynctest
     async def test_iscoroutinefunction(self) -> None:
         assert inspect.iscoroutinefunction(_retryable_coroutine)
```

</details>

## mux `10f71ea`

Five new methods, four of them tested. Grok added two cases to the test that was already there. One
of them, a key whose value is `nil`, is a corner that I had not thought of.

What Grok reported in the end:

> I'll check the change against `HEAD~1` and see which parts the tests miss.
>
> Tests finish in under a second. I'll probe each part of the metadata change.
>
> `MetadataContains` is unused by the tests. I'll add a check that the key is present or absent.
>
> The new test was left out of the probe because it is uncommitted. I'll include that work and check again.
>
> `MetadataContains` was the only gap. A test now fails if that method is removed.
>
> The commit against `HEAD~1` adds route metadata. Six of the seven parts were already covered or could not be removed without breaking the build. `Route.MetadataContains` was unused, so emptying it still left `go test ./...` passing.
>
> I added two cases to `TestRouteMetadata` in `route_test.go`:
>
> - A set key, including one whose value is nil, is reported as present, and a missing key is not.
> - A route with no metadata reports the key as absent.
>
> Re-checking `route.go:149-152` with the new test marks that part noticed.
>
> Left as inconclusive, not as open gaps: removing `ErrMetadataKeyNotFound` or the `metadata` field stops the tests from compiling, because the existing tests already depend on both.

<details>
<summary>What it changed</summary>

```diff
diff --git a/route_test.go b/route_test.go
index 283c3ad..9e1273b 100644
--- a/route_test.go
+++ b/route_test.go
@@ -137,6 +137,29 @@ func TestRouteMetadata(t *testing.T) {
 
 	}).Metadata("key", "value")
 
+	router.HandleFunc("/contains", func(w http.ResponseWriter, r *http.Request) {
+		route := CurrentRoute(r)
+
+		if !route.MetadataContains("key") {
+			t.Fatal("Expected metadata to contain 'key'")
+		}
+
+		if !route.MetadataContains("nil-key") {
+			t.Fatal("Expected metadata to contain 'nil-key'")
+		}
+
+		if route.MetadataContains("missing") {
+			t.Fatal("Expected metadata not to contain 'missing'")
+		}
+	}).Metadata("key", "value").Metadata("nil-key", nil)
+
+	router.HandleFunc("/contains-empty", func(w http.ResponseWriter, r *http.Request) {
+		route := CurrentRoute(r)
+		if route.MetadataContains("key") {
+			t.Fatal("Expected metadata not to contain 'key'")
+		}
+	})
+
 	t.Run("get metadata map", func(t *testing.T) {
 		req := newRequest("GET", "/")
 		router.ServeHTTP(rw, req)
@@ -151,4 +174,14 @@ func TestRouteMetadata(t *testing.T) {
 		req := newRequest("GET", "/single-value-fallback")
 		router.ServeHTTP(rw, req)
 	})
+
+	t.Run("metadata contains", func(t *testing.T) {
+		req := newRequest("GET", "/contains")
+		router.ServeHTTP(rw, req)
+	})
+
+	t.Run("metadata contains on empty map", func(t *testing.T) {
+		req := newRequest("GET", "/contains-empty")
+		router.ServeHTTP(rw, req)
+	})
 }
```

</details>
