# revertest

Your pull request is green. Which of its changes would the tests miss?

revertest undoes each change in a branch, one at a time, and runs the tests again. If they still
pass, no test notices that change. It can then ask Grok to write the missing test, and it accepts
the answer only if the test passes with the change and fails without it.

```console
$ revertest check main --test "python -m unittest"

UNNOTICED: the tests still pass with this undone

  shop.py:15-19  empty the new function shipping()
    +def shipping(amount):
    +    """Orders of 100 or more ship for free."""
    +    if amount >= 100:
    +        return 0
    +    return 8

3 of 4 probed changes are noticed by the tests (1 unnoticed).
```

A coverage report shows most of `shipping()` as covered, because a test calls it. That test never
looks at the result.

## On real code

structlog [fixed a bug](https://github.com/hynek/structlog/commit/ba04ac2) where async log calls
reported the wrong thread. The change comes with a good test, for `ainfo()`:

```console
$ revertest check ba04ac2~1 --head ba04ac2 --test "PYTHONPATH=src python -m pytest -q -x tests"

UNNOTICED: the tests still pass with this undone

  src/structlog/_native.py:64-67  remove 4 lines, together with the changes at 78
    +    # Capture thread-specific info before handing off to the executor.
    +    thread_token = _ASYNC_CALLING_THREAD.set(
    +        (threading.get_ident(), threading.current_thread().name)
    +    )
    +        _ASYNC_CALLING_THREAD.reset(thread_token)
...
11 of 18 probed changes are noticed by the tests (6 unnoticed, 1 inconclusive).
```

These lines fix the same bug in `aexception()`. If they got lost later, that call would report
`asyncio_0` instead of `MainThread` again, and no test would fail. Running both versions by hand
confirmed it.

[The field notes](docs/field-notes.md) have the results for 76 commits of 18 projects, and what
revertest got wrong along the way. In one of them, Rust's `log`, the untested part sat right next to
a real bug, which the maintainers found and fixed the same day.

## Try it

You need Python 3.10 or later, and git. There is nothing else to install, and no API key is needed.

```sh
pip install .       # in a clone of this repository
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
`grok-4.7` by default, and `store: false`.

## Before you run it

- **It runs code.** `check` runs your tests on the branch, so treat somebody else's pull request the
  way you would treat running it by hand. `prove` also runs tests that a model wrote, on your
  machine, before you have read them. Use a container or CI for anything you do not trust.
- **It sends code to xAI.** Only `prove` does, and only the parts that `--dry-run` shows.
- **The API key stays out of the tests.** `XAI_API_KEY` is removed from their environment.

## In CI

`check` needs no secrets, so it can run on pull requests from forks:

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- run: pip install git+https://github.com/duke-labs4343/revertest
# Install your project and its test tools here, as in your other jobs.
- run: revertest check "origin/$BASE" --markdown report.md
  env:
    BASE: ${{ github.base_ref }}
- run: cat report.md >> "$GITHUB_STEP_SUMMARY"
```

`--strict` makes it exit with 1 if there are gaps. Start without it: a gap is a question for the
reviewer, not always a mistake.

Other options worth knowing: `--uncommitted` checks work in progress, `--link node_modules` and
`--setup "npm ci"` prepare the temporary checkout, `--jobs 4` checks several files at once, and
`--list` shows the parts without running anything.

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
`check` has been used on real projects. `prove` has been tested against a stand-in for the xAI API
and with hand-written answers, but **not yet against the live API**.

```sh
pip install -e ".[dev]"
python -m pytest
```

MIT license.
