# revertest

[![CI](https://github.com/duke-labs4343/revertest/actions/workflows/ci.yml/badge.svg)](https://github.com/duke-labs4343/revertest/actions/workflows/ci.yml)

Your tests pass. Which parts of the change would they miss?

revertest undoes each part of a change, one at a time, and runs the tests again. If they still pass,
nothing checks that part. Then Grok writes the missing test, and revertest accepts it only if it
passes with the change and fails without it.

![Undoing each part of a commit in gorilla/mux. The tests notice four of the five new methods.](docs/demo.gif)

[Try it in your browser](https://duke-labs4343.github.io/revertest/), on real commits. It replays recorded results, so there is
nothing to install.

This matters most when an AI wrote both the code and the tests. "Done, and all tests pass" is easy
to say, and it does not show that the tests check anything.

## Use it in Grok Build

```sh
grok plugin install duke-labs4343/revertest --trust
```

Then type `/revertest` on a branch. Grok finds the parts that nothing checks, writes tests for them,
and has to show with a second run that each test really notices its part. It leaves out gaps that
need no test, and says which ones.

I tried that with `grok-4.7` on three commits. One of them is xAI's own
[client for realtime voice](https://github.com/xai-org/xai-sdk-ts/commit/c3f6966), with 45 parts to
check. The tests missed four. Grok wrote a test for the one that matters, a timer that could keep a
program from ending, and explained why the other three need none.
[What it did, step by step](docs/plugin-run.md)

## On real code

xAI's Python SDK [lets a video have a last frame and keyframes](https://github.com/xai-org/xai-sdk-python/commit/dbe16ef)
since September. The change comes with good tests, for `generate()` and `prepare()`. There is a
third method that takes the same arguments:

```console
$ revertest check dbe16ef~1 --head dbe16ef --test "PYTHONPATH=src python -m pytest -q -x -n 10 tests"

UNNOTICED: the tests still pass with this undone
...
  src/xai_sdk/sync/video.py:256-258  remove 3 lines
    +            last_frame_url=last_frame_url,
    +            last_frame_file_id=last_frame_file_id,
    +            keyframes=keyframes,
```

These lines are in `start()`. If they got lost, it would accept a last frame and ignore it, and no
test would fail. `revertest prove` gave this gap to Grok, and got a test that holds up. Its first
half:

```python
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
```

**[Grok on 14 real gaps](docs/live-run.md).** In one run with `grok-4.7`, nine got a test that held
up. For four, Grok explained why there is nothing to test, and was right each time. In the last one,
revertest turned down three tests that did not notice the change. The run cost $1.28.

**[Field notes](docs/field-notes.md)** on 76 commits of 18 projects, such as click, cobra and
fastify, and on both of xAI's SDKs. They also say what revertest got wrong along the way. In Rust's
`log`, the untested part sat right next to a real bug, which the maintainers found and fixed the
same day.

## Use it on the command line

You need Python 3.10 or later, and git. There is nothing else to install, and no API key is needed
to find gaps.

```sh
pip install git+https://github.com/duke-labs4343/revertest
revertest demo      # a guided run on a small made-up project
```

In your own project, on a branch:

```sh
revertest check main
```

revertest guesses the test command. Pass `--test "..."` to set it, and add your test runner's
"stop at the first failure" option, such as `-x` for pytest, to make it much faster.

## What it does

For each changed source file, revertest splits the diff into small parts and works out how to undo
each one:

| Part of the change | How it is undone |
| --- | --- |
| Edited or removed lines | The old lines are put back |
| A new function | It returns at once, because removing it would only break whatever imports it |
| A new name and the lines that use it | Both are undone together, because one alone would only cause an error about the name |
| Parts that only run or compile together | They are undone together too |
| Comments, docstrings, type hints | Skipped. No test should notice them |

Then it runs your test command once for each part, and reports one of four verdicts:

- **noticed**: the tests fail without it.
- **unnoticed**: the tests still pass without it.
- **not loaded**: the tests pass even when the file is deliberately broken, so they never use it.
- **inconclusive**: the tests cannot even start without it, which proves nothing.

All of this happens in temporary git worktrees. Your checkout is not touched.

| Language | How well revertest knows it |
| --- | --- |
| Python | Parses it, so everything above works |
| Go, JavaScript, TypeScript, Rust | Finds functions and names by their layout, as gofmt, prettier and rustfmt write them |
| Java, C and others | Undoes lines, and keeps brackets in pairs |

A new Rust function returns an empty value of its type, or panics if that is not easy to say. Tests
that live in the same file as the code are left out.

## Have Grok write the missing test

```sh
export XAI_API_KEY=...            # from https://console.x.ai
revertest prove main              # writes to .revertest/, never into your test suite
revertest prove main --dry-run    # shows what would be sent, needs no key
```

For each gap, Grok gets the change, the file around it, and one existing test to copy the style
from. It answers with a test file, or says that the change cannot be tested. revertest does not take
its word for the test. It is accepted only if all of this holds:

1. The test suite passes with the new test and the full change.
2. It fails when that one part of the change is undone, and not because of an import error.
3. It passes again afterwards, to catch flaky tests.

If a test is rejected, Grok gets the reason and the test output, and tries again, three times at
most. A test that reads the source code instead of running it is turned down as well.

This uses the [Responses API](https://docs.grok.com/developers/rest-api-reference/inference/responses)
with [structured outputs](https://docs.grok.com/developers/model-capabilities/text/structured-outputs),
`grok-4.7` by default, and `store: false`. Grok thinks before it answers, and that is most of the
cost. `--effort` sets how hard it thinks (`medium` by default), and `--budget 0.50` sends no new
request once 50 cents are spent.

## Before you run it

- **It runs code.** `check` runs your tests on the branch, so treat somebody else's pull request the
  way you would treat running it by hand. `prove` also runs tests that a model wrote, on your
  machine, before you have read them. Use a container or CI for anything you do not trust.
- **It sends code to xAI.** Only `prove` does, and only the parts that `--dry-run` shows.
- **The API key stays out of the tests.** `XAI_API_KEY` is removed from their environment.

## In CI

As a GitHub Action, on pull requests. It needs no secrets, so it also works for pull requests from
forks, and the report ends up on the summary page of the run.

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
# Install your project and its test tools here, as in your other jobs.
- uses: duke-labs4343/revertest@main
  with:
    test: python -m pytest -q -x
```

`strict: true` makes the job fail if there are gaps (`--strict` on the command line). Start without
it: a gap is a question for the reviewer, not always a mistake.

Other options worth knowing: `--uncommitted` checks work in progress, `--only shop.py:15-19` looks
at one part again after you wrote a test for it, `--link node_modules` and `--setup "npm ci"`
prepare the temporary checkout, `--jobs 4` checks several files at once, and `--list` shows the
parts without running anything.

## What it cannot tell you

- "Noticed" means that the tests fail without a change. It does not mean that they check it well,
  or that the change is right.
- If two files changed together, undoing one can break the other. That counts as noticed, although
  no test may check the behaviour itself.
- revertest can tell "could not start" from "failed" for pytest, unittest, `go test` and
  `cargo test`, and for JavaScript that does not parse. With other test runners, a broken import or
  build counts as noticed.
- Code for another platform or language version looks untested if the tests here never reach it.
- Skipped tests look like missing tests. revertest warns when the test run skipped some.
- New constants and class attributes next to new functions are listed as not probed.
- It takes one test run for each part of the change. Slow suites need a narrower `--test`.
- It is written for Linux and macOS. Windows is untested.

## Related work

Undoing a change to see if a test fails is an old habit, and the idea of doing it for every hunk is
not new either. [The Hunk Necessity Test](https://dev.to/datars_7274/the-hunk-necessity-test-prove-every-line-of-an-oss-patch-is-load-bearing-2e7g)
describes it well. [mutmut](https://github.com/boxed/mutmut) and
[Stryker](https://stryker-mutator.io) go further and invent small bugs, which finds more and takes
longer. revertest adds the handling of new functions and names, the check that a file is loaded at
all, and the loop that has a model write a test and then proves it by running it.

## Status

This is a new project, first written in December 2026 with a lot of help from AI (Claude Code).
All of it has been run for real: `check` on the commits in the field notes, `prove` with the live
API, and the plugin in Grok Build. The numbers are small, and I know of nobody else who uses it yet.

```sh
pip install -e ".[dev]"
python -m pytest
```

MIT license.
