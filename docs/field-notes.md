# Field notes

revertest 0.1.0 on 15 real commits, December 2026.

The commits were picked by a rule, not by their results: the five most recent commits in each
project that touch both the source and the tests, without merges. The projects are not at fault for
anything here. They are well tested, which makes them a fair trial.

| Commit | Parts probed | Noticed | Unnoticed | Not loaded | Inconclusive |
| --- | --- | --- | --- | --- | --- |
| boltons `73838fc` | 1 | 1 | 0 | 0 | 0 |
| boltons `8a49b74` | 2 | 1 | 1 | 0 | 0 |
| boltons `1c2db46` | 2 | 1 | 1 | 0 | 0 |
| boltons `922e7b2` | 12 | 11 | 1 | 0 | 0 |
| boltons `2ecf547` | 1 | 1 | 0 | 0 | 0 |
| click `b55b5e2` | 3 | 0 | 1 | 2 | 0 |
| click `4b302e6` | 3 | 0 | 3 | 0 | 0 |
| click `7a81527` | 23 | 18 | 4 | 0 | 1 |
| click `4e32cda` | 13 | 13 | 0 | 0 | 0 |
| click `0fde8db` | 2 | 1 | 1 | 0 | 0 |
| humanize `318888d` | 1 | 1 | 0 | 0 | 0 |
| humanize `a2006ea` | 2 | 2 | 0 | 0 | 0 |
| humanize `8bf85bb` | 0 | 0 | 0 | 0 | 0 |
| humanize `392aef7` | 1 | 1 | 0 | 0 | 0 |
| humanize `ca892b3` | 1 | 1 | 0 | 0 | 0 |
| **All** | **67** | **52** | **12** | **2** | **1** |

One run of the tests took 2 to 9 seconds. The largest commit, with 23 parts, took two minutes.

## What the gaps were

**A fix made in two places, tested in one.** boltons `8a49b74` fixes extending a multi-value
dictionary with itself. The same line changed in `dictutils.py` and in the copy of that class in
`urlutils.py`. Only the first has a test. Undoing the second goes unnoticed, although it changes the
result: `QueryParamDict([("a", 1), ("a", 2)])`, extended with itself, loses one value. Running
both versions by hand confirmed it.

**A step that this platform cannot check.** boltons `1c2db46` removes the oldest file before it
rotates the rest. On Linux, renaming a file replaces the target anyway, so the tests pass without
that step. On Windows it would matter.

**A changed condition.** In click `7a81527`, a new comparison in how an option's off switch is
recognised (`core.py:1581`) can be swapped for the old one without a failing test.

**Changes that need no test.** The rest: a leftover line removed, the wording of a warning, a type
in a class body, two refactorings that are not meant to change anything, deprecated code that was
taken out, and `docs/conf.py`, which the tests never load. This is why `--strict` is not the
default. A gap is a question for the reviewer.

## What the tool got wrong at first

- **Skipped tests looked like missing tests.** Two changes in humanize `a2006ea` were reported as
  unnoticed. They do have tests, but those skip themselves when the translation files are not
  compiled. With the files compiled, both are noticed. revertest now warns when tests were skipped.
- **Changes looked tested when they were only tangled up.** Undoing a new constant, but not the line
  that uses it, ends in a `NameError`, and the tests fail for the wrong reason. Such lines are now
  undone together.
- **Documentation counted as behaviour.** Texts below attributes, and definitions that a commit
  deletes, are now skipped.

## On itself

revertest also checked its own first version, as one change with 118 parts. Four functions could be
emptied without a failing test. One guesses the base branch. The other three decide which edits are
too small to matter, and emptying them would have made revertest skip real changes without a word.
All four have tests now.

## How to repeat it

```sh
revertest check 8a49b74~1 --head 8a49b74 --test "PYTHONPATH=. python -m pytest -q -x tests"
```

The tests ran on Linux with Python 3.13 and without network access, so boltons ran without
`test_socketutils`. humanize ran without `test_benchmarks.py`, and with a `--setup` command that
compiles its translations and writes its version file. In click, 24 tests were skipped.
