# Grok on real gaps

`revertest prove` on 14 real gaps, with `grok-4.7` at medium effort, on 25 December 2026:

- **9 tests proven**, two of them for gaps in xAI's own SDKs. Six held up at the first try, and three
  after revertest had turned down one or two.
- **4 times "nothing to test"**, and right each time. For one of these I had expected a test, and Grok
  showed me that I had misread the code.
- **1 case without a result.** There was nothing to test, but Grok kept trying. None of its three
  tests noticed the change, so revertest turned them all down.

The run took 35 minutes, 20 requests and $1.28. Most of that is for thinking: Grok wrote 160,000
tokens, and only a small part of them are the tests.

Each case is a part of a real commit that no test in the project notices, as described in the
[field notes](field-notes.md). Grok gets the change, the file around it and one existing test, and
answers with a new test, or with the reason why there is nothing to test. revertest accepts a test
only if the suite passes with it, fails when the part is undone, and passes again afterwards.

The first twelve cases and the expected answers were fixed before the first run. The two from xAI's
own SDKs were added later that day, also before Grok got to see them.

| Commit | Part | Expected | Result | Tries turned down | Cost |
| --- | --- | --- | --- | --- | --- |
| [structlog `ba04ac2`](https://github.com/hynek/structlog/commit/ba04ac2) | `src/structlog/_native.py:64-67` | a test | **test proven** | 1 | $0.12 |
| [tenacity `b6201ec`](https://github.com/jd/tenacity/commit/b6201ec) | `tenacity/asyncio/__init__.py:155-157` | a test | **test proven** | 2 | $0.10 |
| [boltons `8a49b74`](https://github.com/mahmoud/boltons/commit/8a49b74) | `boltons/urlutils.py:1229` | a test | nothing to test |  | $0.06 |
| [mux `10f71ea`](https://github.com/gorilla/mux/commit/10f71ea) | `route.go:149-152` | a test | **test proven** |  | $0.03 |
| [mux `fe14465`](https://github.com/gorilla/mux/commit/fe14465) | `mux.go:293-296` | a test | **test proven** |  | $0.04 |
| [fastify `8232814`](https://github.com/fastify/fastify/commit/8232814) | `lib/reply.js:400` | a test | **test proven** |  | $0.09 |
| [bitflags `80f2193`](https://github.com/bitflags/bitflags/commit/80f2193) | `src/lib.rs:615-616` | a test | **test proven** | 1 | $0.32 |
| [log `0d71d3c`](https://github.com/rust-lang/log/commit/0d71d3c) | `src/kv/key.rs:117-119` | a test | **test proven** |  | $0.03 |
| [tenacity `26f719d`](https://github.com/jd/tenacity/commit/26f719d) | `tenacity/asyncio/__init__.py:124` | nothing to test | no test held up | 3 | $0.27 |
| [boltons `922e7b2`](https://github.com/mahmoud/boltons/commit/922e7b2) | `boltons/fileutils.py:533` | nothing to test | nothing to test |  | $0.03 |
| [cobra `4af7b64`](https://github.com/spf13/cobra/commit/4af7b64) | `completions.go:378` | nothing to test | nothing to test |  | $0.03 |
| [itoa `cbdcfb6`](https://github.com/dtolnay/itoa/commit/cbdcfb6) | `src/lib.rs:176` | nothing to test | nothing to test |  | $0.02 |
| [xai-sdk-ts `c3f6966`](https://github.com/xai-org/xai-sdk-ts/commit/c3f6966) | `src/realtime.ts:107-109` | a test | **test proven** |  | $0.10 |
| [xai-sdk-python `dbe16ef`](https://github.com/xai-org/xai-sdk-python/commit/dbe16ef) | `src/xai_sdk/sync/video.py:233-235` | a test | **test proven** |  | $0.05 |

## Where Grok saw nothing to test

- **boltons**, `boltons/urlutils.py:1229`: The edited update_extend lives on the vendored OrderedMultiDict, which urlutils immediately replaces with dictutils.OrderedMultiDict before QueryParamDict or any public name is bound. With that import succeeding, undoing the line cannot change behavior a caller can observe.
- **boltons**, `boltons/fileutils.py:533`: Restoring the removed start_depth assignment only recreates an unused local; depth limiting still uses os.path.relpath, so no caller-visible behaviour changes.
- **cobra**, `completions.go:378`: The rewritten condition is logically identical to the old one by De Morgan's law: !(ok && !flagCompletion) is exactly !ok || flagCompletion, so restoring the old line cannot change any observable completion behaviour.
- **itoa**, `src/lib.rs:176`: The edit only swaps a bounds-checked write of '-' for an unchecked write at the same index. For every integer the public formatter accepts, that index is in range, so the returned string is identical either way.

The first of these is the one that I got wrong. The [field notes](field-notes.md) used to call it a
gap.

## Where the check could be better

- **bitflags.** Grok's first test was the natural one, and revertest turned it down: without the
  change, it does not compile, and a test that cannot start says nothing about behaviour. The second
  one gets around that with a trait that stands in for the missing method. For a new method in a
  macro, the rule is too strict.
- **xai-sdk-python.** The test is for the normal client, but it is in the folder for the async one.
  revertest had shown Grok an example from that folder.
- **Empty answers.** Three times, Grok sent a test file with nothing in it. Those count as turned
  down, and the next answer was a real one.

## The tests that Grok wrote

As they came back, unchanged. None of them was sent to the projects.

<details>
<summary><b>structlog</b>, <code>src/structlog/_native.py:64-67</code></summary>

The thread fix in ainfo() is tested. The same fix in aexception() is not.

Turned down first: an empty answer.

`tests/test_aexception_calling_thread.py`

```python
# SPDX-License-Identifier: MIT OR Apache-2.0
# This file is dual licensed under the terms of the Apache License, Version
# 2.0, and the MIT License.  See the LICENSE file in the root of this
# repository for complete details.

import logging
import threading

from structlog import make_filtering_bound_logger
from structlog.processors import CallsiteParameter, CallsiteParameterAdder


async def test_aexception_reports_calling_thread(cl):
    """
    aexception reports the calling thread, not the executor thread.
    """
    bl = make_filtering_bound_logger(logging.INFO)(
        cl,
        [CallsiteParameterAdder([CallsiteParameter.THREAD, CallsiteParameter.THREAD_NAME])],
        {},
    )

    await bl.aexception("boom")

    event = cl.calls[0][2]

    assert threading.get_ident() == event["thread"]
    assert threading.current_thread().name == event["thread_name"]
```

</details>

<details>
<summary><b>tenacity</b>, <code>tenacity/asyncio/__init__.py:155-157</code></summary>

A wait strategy that counts as false works in normal code, and has a test there. The async copy has none.

Turned down first: an empty answer; an empty answer.

`tests/test_async_falsy_wait.py`

```python
import asyncio
import unittest

from tenacity import RetryError, stop_after_attempt
from tenacity.asyncio import AsyncRetrying


class _FalsyWait:
    """Wait strategy that is falsy but still returns a delay."""

    def __bool__(self) -> bool:
        return False

    def __call__(self, retry_state: object) -> float:
        return 3.0


class TestAsyncFalsyWait(unittest.TestCase):
    def test_falsy_wait_is_called(self) -> None:
        """A falsy wait callable must still supply the sleep duration."""
        observed: list[float] = []

        def before_sleep(retry_state: object) -> None:
            observed.append(retry_state.upcoming_sleep)

        async def no_sleep(_delay: object) -> None:
            return None

        async def always_fail() -> None:
            raise RuntimeError("fail")

        async def run() -> None:
            retrying = AsyncRetrying(
                wait=_FalsyWait(),
                stop=stop_after_attempt(2),
                before_sleep=before_sleep,
                sleep=no_sleep,
            )
            with self.assertRaises(RetryError):
                await retrying(always_fail)

        asyncio.run(run())
        self.assertEqual([3.0], observed)
```

</details>

<details>
<summary><b>mux</b>, <code>route.go:149-152</code></summary>

One of five new methods has no test.

`route_metadata_contains_test.go`

```go
package mux

import "testing"

func TestRouteMetadataContains(t *testing.T) {
	route := NewRouter().NewRoute().Metadata("key", "value")

	if !route.MetadataContains("key") {
		t.Fatal("expected metadata to contain key")
	}
	if route.MetadataContains("missing") {
		t.Fatal("expected metadata not to contain missing key")
	}
}
```

</details>

<details>
<summary><b>mux</b>, <code>mux.go:293-296</code></summary>

The new option is tested by setting the field. The method that users call is not.

`omit_router_from_context_test.go`

```go
package mux

import (
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestOmitRouterFromContext(t *testing.T) {
	r := NewRouter()
	r.OmitRouterFromContext(true)

	called := false
	r.HandleFunc("/", func(w http.ResponseWriter, req *http.Request) {
		called = true
		if got := CurrentRouter(req); got != nil {
			t.Errorf("CurrentRouter() = %v, want nil", got)
		}
	})

	req := httptest.NewRequest(http.MethodGet, "/", nil)
	r.ServeHTTP(httptest.NewRecorder(), req)
	if !called {
		t.Fatal("handler was not called")
	}
}
```

</details>

<details>
<summary><b>fastify</b>, <code>lib/reply.js:400</code></summary>

One of several places that now tidy up a content type before they look up its schema.

`test/reply-serialization-content-type.test.js`

```js
'use strict'

const { test } = require('node:test')
const Fastify = require('..')

test('getSerializationFunction resolves a serializer when content type has parameters', (t, done) => {
  t.plan(3)

  const fastify = Fastify()

  fastify.get('/', {
    schema: {
      response: {
        200: {
          content: {
            'application/json': {
              schema: {
                type: 'object',
                properties: {
                  hello: { type: 'string' }
                }
              }
            }
          }
        }
      }
    }
  }, function (request, reply) {
    const serialize = reply.getSerializationFunction(200, 'application/json; charset=utf-8')
    reply.send(serialize({ hello: 'world' }))
  })

  fastify.inject({
    method: 'GET',
    url: '/'
  }, (error, res) => {
    t.assert.ifError(error)
    t.assert.strictEqual(res.statusCode, 200)
    t.assert.deepStrictEqual(res.json(), { hello: 'world' })
    done()
  })
})
```

</details>

<details>
<summary><b>bitflags</b>, <code>src/lib.rs:615-616</code></summary>

The new method is in both forms of the bitflags! macro. The tests use one of them.

Turned down first: with the part undone the tests cannot start, which is not an assertion about behaviour.

`tests/impl_equal_names.rs`

```rust
#![no_std]

use bitflags::bitflags;

#[derive(Clone, Copy)]
struct Flags(u32);

bitflags! {
    impl Flags: u32 {
        const A = 0b00000001;
        const B = 0b00000010;
        const AB = 0b00000011;
    }
}

struct MissingEqualNames;

impl MissingEqualNames {
    fn count(self) -> usize {
        0
    }
}

trait IterEqualNamesFallback {
    fn iter_equal_names(&self) -> MissingEqualNames {
        MissingEqualNames
    }
}

impl<T: ?Sized> IterEqualNamesFallback for T {}

#[test]
fn impl_mode_iter_equal_names_yields_defined_names() {
    assert!(Flags::A.iter_equal_names().count() >= 1);
    assert!(Flags::AB.iter_equal_names().count() >= 1);
}
```

</details>

<details>
<summary><b>log</b>, <code>src/kv/key.rs:117-119</code></summary>

The new ordering of keys has no test, and cmp() right next to it was still wrong in this commit.

`tests/kv_key_ord.rs`

```rust
#![cfg(feature = "kv_unstable")]

use log::kv::Key;

#[test]
fn key_partial_cmp_orders_by_string_content() {
    let a = Key::from_str("a");
    let b = Key::from_str("b");
    let a_static = Key::from_str_static("a");

    assert!(a < b);
    assert!(b > a);
    assert!(a <= a_static);
    assert!(a_static >= a);
    assert_eq!(a.partial_cmp(&b), Some(std::cmp::Ordering::Less));
    assert_eq!(a.partial_cmp(&a_static), Some(std::cmp::Ordering::Equal));
    assert_eq!(b.partial_cmp(&a), Some(std::cmp::Ordering::Greater));
}
```

</details>

<details>
<summary><b>xai-sdk-ts</b>, <code>src/realtime.ts:107-109</code></summary>

A timer must not keep the program running. That is tested for requests, but not for the realtime connection.

`test/realtime-connect-timeout.test.ts`

```ts
import { afterEach, describe, expect, it, vi } from "vitest";
import { connectRealtime, type RealtimeWebSocketConstructor } from "../src/index.js";

class HangingWebSocket {
  readyState = 0;
  binaryType = "blob";

  constructor(
    readonly url: string,
    readonly init?: unknown,
  ) {}

  addEventListener(): void {}

  removeEventListener(): void {}

  send(): void {}

  close(): void {
    this.readyState = 3;
  }
}

describe("realtime connect timeout", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("does not keep the event loop alive while the socket is still connecting", async () => {
    const captured: Array<ReturnType<typeof setTimeout>> = [];
    const realSetTimeout = globalThis.setTimeout;
    vi.spyOn(globalThis, "setTimeout").mockImplementation((...args: Parameters<typeof setTimeout>) => {
      const timer = realSetTimeout(...args);
      captured.push(timer);
      return timer;
    });

    const controller = new AbortController();
    let pending: Promise<unknown> = Promise.resolve();
    try {
      pending = connectRealtime({
        clientSecret: "ephemeral-secret",
        timeout: 60_000,
        signal: controller.signal,
        WebSocket: HangingWebSocket as unknown as RealtimeWebSocketConstructor,
      });
      pending.catch(() => {});

      expect(captured).toHaveLength(1);
      expect(captured[0]!.hasRef()).toBe(false);
    } finally {
      controller.abort();
      for (const timer of captured) clearTimeout(timer);
      vi.restoreAllMocks();
      await pending.catch(() => {});
    }
  });
});
```

</details>

<details>
<summary><b>xai-sdk-python</b>, <code>src/xai_sdk/sync/video.py:233-235</code></summary>

Videos can have a last frame and keyframes. That is tested for generate() and prepare(), but not for start().

`tests/aio/sync_video_start_frames_test.py`

```python
import pytest

from xai_sdk import Client
from xai_sdk.proto import image_pb2, video_pb2

from .. import server


@pytest.fixture(scope="module")
def client():
    with server.run_test_server() as port:
        yield Client(api_key=server.API_KEY, api_host=f"localhost:{port}")


def test_start_passes_last_frame_and_keyframes(client: Client):
    server.clear_last_video_request()

    client.video.start(
        prompt="foo",
        model="grok-imagine-video-1.5",
        last_frame_url="https://example.com/last.jpg",
        keyframes=[{"image_file_id": "file_kf", "timestamp": 2.0}],
    )

    request = server.get_last_video_request()
    assert request is not None
    assert request.last_frame == image_pb2.ImageUrlContent(
        image_url="https://example.com/last.jpg", detail=image_pb2.ImageDetail.DETAIL_AUTO
    )
    assert list(request.keyframes) == [
        video_pb2.VideoKeyframe(
            image=image_pb2.ImageUrlContent(
                file_id="file_kf", detail=image_pb2.ImageDetail.DETAIL_AUTO
            ),
            timestamp_s=2.0,
        ),
    ]


def test_start_passes_last_frame_file_id(client: Client):
    server.clear_last_video_request()

    client.video.start(prompt="foo", model="grok-imagine-video-1.5", last_frame_file_id="file_last")

    request = server.get_last_video_request()
    assert request is not None
    assert request.last_frame == image_pb2.ImageUrlContent(
        file_id="file_last", detail=image_pb2.ImageDetail.DETAIL_AUTO
    )
```

</details>

## What went wrong before this run

This was the fifth run. The others used older versions of revertest on the same day:

1. [A first try](https://github.com/duke-labs4343/revertest/actions/runs/51773659346) with one case,
   boltons. Grok said that there is nothing to test, as it did each time it got this case.
2. [The first twelve](https://github.com/duke-labs4343/revertest/actions/runs/51773842926). Five
   tests were proven. revertest turned down a good Rust test because of its file name. Two requests
   got no answer within ten minutes, and the budget did not reach the last four cases.
3. [The six that were left](https://github.com/duke-labs4343/revertest/actions/runs/51777018176). One
   more test was proven, after Grok had thought for eight minutes. Two more requests got no answer.
   It turned out that `max_output_tokens` does not limit thinking, so revertest gave up on answers
   that were still being worked on. Now it streams them, asks for medium effort instead of high, and
   has a budget.
4. [The two from xAI's SDKs](https://github.com/duke-labs4343/revertest/actions/runs/51779036930),
   with the old version. I stopped it after the first test was proven, to start this one.

The answers in the second and third run cost $0.72. The four requests without an answer, and the
first and fourth run, come on top.

## How to repeat it

Fork the repository, save an xAI API key as the secret `XAI_API_KEY`, and start the workflow "Live
run with Grok". Or run it on Linux:

```sh
python bench/run.py --gaps-only          # only confirm that the gaps are there; needs no key
XAI_API_KEY=... python bench/run.py      # the real thing
```

[cases.json](../bench/cases.json) has the cases, [live-run.json](live-run.json) has every answer
that Grok gave in this run, and [the log](https://github.com/duke-labs4343/revertest/actions/runs/51780463965) is on GitHub.
