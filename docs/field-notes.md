# Field notes

revertest on 58 real commits of 13 open-source projects, December 2026.

The commits were picked by a rule, not by their results: the four or five most recent commits in
each project that touch both the source and the tests, without merges. The projects are not at fault
for anything here. They are well tested, which makes them a fair trial.

| Project | Language | Commits | Parts probed | Noticed | Unnoticed | Not loaded | Inconclusive |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [click](https://github.com/pallets/click) | Python | 5 | 34 | 22 | 9 | 2 | 1 |
| [boltons](https://github.com/mahmoud/boltons) | Python | 5 | 18 | 15 | 3 | 0 | 0 |
| [humanize](https://github.com/python-humanize/humanize) | Python | 5 | 5 | 5 | 0 | 0 | 0 |
| [attrs](https://github.com/python-attrs/attrs) | Python | 4 | 31 | 19 | 4 | 0 | 8 |
| [structlog](https://github.com/hynek/structlog) | Python | 4 | 34 | 15 | 17 | 0 | 2 |
| [tenacity](https://github.com/jd/tenacity) | Python | 4 | 14 | 12 | 2 | 0 | 0 |
| [mux](https://github.com/gorilla/mux) | Go | 4 | 18 | 11 | 4 | 0 | 3 |
| [chi](https://github.com/go-chi/chi) | Go | 5 | 15 | 12 | 2 | 0 | 1 |
| [cobra](https://github.com/spf13/cobra) | Go | 5 | 18 | 4 | 13 | 0 | 1 |
| [commander](https://github.com/tj/commander.js) | JavaScript | 4 | 5 | 5 | 0 | 0 | 0 |
| [express](https://github.com/expressjs/express) | JavaScript | 4 | 4 | 4 | 0 | 0 | 0 |
| [fastify](https://github.com/fastify/fastify) | JavaScript | 5 | 30 | 26 | 4 | 0 | 0 |
| [hookable](https://github.com/unjs/hookable) | TypeScript | 4 | 3 | 3 | 0 | 0 | 0 |
| **All** | | **58** | **229** | **153** | **58** | **2** | **16** |

A low number is not a bad grade. One commit in cobra only rewrites code in a neater way, and one in
structlog only prepares for Python 3.15. No test should notice either, and none does. Together they
are 24 of the 58 unnoticed parts.

## What the gaps were

**A fix made in several places, tested in one.** This came up three times.

- structlog [`ba04ac2`](https://github.com/hynek/structlog/commit/ba04ac2) makes async log calls
  report the thread they came from. The test covers `ainfo()`. With the same fix undone in
  `aexception()`, that call reports `asyncio_0` instead of `MainThread`.
- tenacity [`b6201ec`](https://github.com/jd/tenacity/commit/b6201ec) lets a wait strategy be an
  object that counts as false, such as an empty list with a `__call__`. The fix is in the normal and
  in the async code, and the test covers the normal one. With the async part undone, the strategy is
  never called, and the wait is 0 seconds.
- boltons [`8a49b74`](https://github.com/mahmoud/boltons/commit/8a49b74) fixes extending a
  multi-value dictionary with itself. The same line changed in `dictutils.py` and in the copy of
  that class in `urlutils.py`. Only the first has a test. With the second undone,
  `QueryParamDict([("a", 1), ("a", 2)])`, extended with itself, loses one value.

**Cleaning up.** The same structlog change resets a context variable after each call. Five of those
resets can go without a failing test. With the ones in `_native.py` undone, a log call that follows
in `asyncio.to_thread` claims to come from `MainThread`.

**A new method that no test calls.** mux [`10f71ea`](https://github.com/gorilla/mux/commit/10f71ea)
adds five methods for metadata on routes. Four are checked, and `MetadataContains` is not. The same
goes for `OmitRouterFromContext` in [`fe14465`](https://github.com/gorilla/mux/commit/fe14465).

**Code for another platform or version.** boltons `1c2db46` removes the oldest file before it
rotates the rest, which only matters on Windows. attrs `bc28ba9` has a branch for Python 3.10, and
these tests ran on 3.13.

**Changes that need no test.** The rest: refactorings, a leftover line removed, the wording of an
error, a type in a class body, and deprecated code that was taken out. This is why `--strict` is not
the default. A gap is a question for the reviewer.

The boltons, tenacity and structlog gaps were confirmed by hand, by running the code with and
without the part. For the tenacity and mux (`MetadataContains`) gaps, a test written by hand was put
through the check that `revertest prove` uses, and accepted. A weaker test for mux, which only asks
for a key that was never set, was turned down.

## What the tool got wrong at first

Each of these came out of a real commit, and has a test now.

- **Code that no longer compiled counted as noticed.** On the first run, revertest reported 18 of 21
  parts in mux as noticed. Fifteen of those had only broken the build. Go and Rust build failures
  are now inconclusive, new Go functions are emptied rather than removed, and parts that only
  compile together are undone together.
- **Changes looked tested when they were only tangled up.** Undoing a new constant but not the line
  that uses it, or bringing back old code but not its import, ends in an error about a name. Such
  parts are undone together now. In click `4e32cda`, eleven "noticed" parts turned out to be one
  edit that renames variables. In structlog `ba04ac2`, this had hidden the gap in `aexception()`.
- **Skipped tests looked like missing tests.** Two changes in humanize `a2006ea` were reported as
  unnoticed. Their tests skip themselves when the translation files are not compiled. With the files
  compiled, both are noticed. revertest now warns when tests were skipped.
- **Formatting counted as a change.** A commit that only reformats hookable had 26 parts to probe.
  It has none now.
- **Documentation and leftovers counted as behaviour.** Texts below attributes, and definitions and
  variables that nothing uses, are now skipped.
- **One large change took two minutes to plan.** That was `3ded2aa` in ky, with 99 parts to probe.
  It took 126 seconds before the first test ran, and takes 7 now, with the same parts.

## How well it reads other languages

Python files are parsed. For Go, JavaScript and TypeScript, revertest goes by the layout of the
code. Three checks on how far that gets:

- It finds 851 of the 859 functions that the TypeScript parser finds in the source of express,
  commander, fastify, hookable, ky and ufo. The other eight are undone line by line.
- Emptying all 639 functions it finds in mux, chi and cobra at once still gives code that compiles.
- Planning, without running any tests, for 515 random recent commits of 21 projects. It never
  crashed, and every Python file with a part undone still parsed. Of the 1,175 files in the other
  languages, three did not. JavaScript like that is inconclusive if the test runner reports it.

## On itself

revertest also checks its own changes. In the first version, four functions could be emptied without
a failing test. In the change that added the other languages, it found one more, and a renamed
variable that it undid only halfway. All of these have tests now.

## How to repeat it

```sh
revertest check 8a49b74~1 --head 8a49b74 --test "PYTHONPATH=. python -m pytest -q -x tests"
```

The tests ran on Linux with Python 3.13, Node 22 and Go 1.27, without network access. A few tests
that fail or take very long in that setup were left out: `test_socketutils` in boltons,
`test_benchmarks.py` in humanize, `TestFailGen…` in cobra, and everything outside `test/*.test.js`
and `test/internals` in fastify. For humanize, a `--setup` command compiles the translations and
writes the version file.
