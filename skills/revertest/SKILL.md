---
name: revertest
description: >-
  Check whether the tests really test a change. Undoes each part of the change, reruns the tests to
  see which parts nothing notices, and closes those gaps with tests that fail without the change.
  Use after writing code and tests, before a commit or a pull request, or when asked what the tests
  miss.
when-to-use: >-
  "do the tests cover this change", "what do the tests miss", "are these tests any good",
  "write the missing tests", "check my branch before I open a pull request"
argument-hint: "[base branch]"
license: MIT
compatibility: Requires git and Python 3.10 or later
metadata:
  short-description: Find the parts of a change that no test notices
---

# revertest

Passing tests do not show that a change is tested. revertest undoes one part of the change at a
time, in a temporary copy, and runs the tests again. A part is a gap if the tests still pass.

Run it as `python3 "${GROK_PLUGIN_ROOT}/bin/revertest"`, shown below as `revertest`. It never changes
the user's files.

## 1. See what there is to check

```sh
revertest check --uncommitted --list
```

- With no base branch, it compares with the main branch. If the user named a base, put it after
  `check`.
- `--uncommitted` includes work that is not committed yet, new files too.

The tests run once for each part, so look at the number of parts and at how long the tests take. If
that is more than a few minutes, narrow the test command to the tests that matter for this change,
or run it in the background.

## 2. Find the gaps

```sh
revertest check --uncommitted --test "python -m pytest -q -x tests"
```

Use the project's own test command, with its option to stop at the first failure. If the project
needs installed packages, use the interpreter that has them, such as `.venv/bin/python`. Pass
`--link node_modules` if the tests need that folder. If it says that a file is never loaded, check
first that the tests import the checkout and not an installed copy (`PYTHONPATH=src`).

The verdicts:

- **unnoticed**: the tests pass without this part. This is a gap.
- **not loaded**: the tests never use the file at all.
- **inconclusive**: the tests cannot start without this part. This says nothing either way.

## 3. Close the gaps

For each gap, read the code and decide:

- **It changes something that a user of the code could see.** Write the smallest test that pins it
  down, next to the existing tests and in their style. Assert on the result, not just that the call
  works. Never read or parse source code in a test.
- **It changes nothing that anybody could see**, such as a faster way to get the same result. Leave
  it, and say so at the end. Do not force a brittle test.
- **It looks wrong.** Do not write a test that locks in a bug. Tell the user what you found.

Change only tests in this step, not the code they check.

## 4. Prove it

Check the same parts again, by the names from the report:

```sh
revertest check --uncommitted --test "..." --strict --only "src/shop.py:15-19"
```

Without `--uncommitted`, your new tests are not part of the check. Repeat `--only` for each gap. It
exits with 0 when no gap is left. If a part is still unnoticed, your test does not test it: fix the
test, and do not explain it away. Stop after three tries and report what is left.

## 5. Report

Tell the user which parts were gaps, which tests you added and what each one pins down, and which
gaps you left open and why. Do not commit unless the user asks.
