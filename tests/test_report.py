import pytest

from revertest.probes import Probe
from revertest.report import Report, as_markdown, as_text
from revertest.runner import NOT_LOADED, NOTICED, UNNOTICED, ProbeResult, RunResult


def report(*verdicts, diff="+x\n", **options):
    probe = Probe("m.py", "revert", "1", "remove 1 line", diff, b"")
    results = [ProbeResult(probe, verdict) for verdict in verdicts]
    return Report("a", "b", "test", 1.0, results, [], **options)


def test_skipped_tests_cast_doubt_on_gaps_only():
    assert "Tests skipped here: 3." in as_text(report(UNNOTICED, skipped_tests=3))
    assert "skipped" not in as_text(report(NOTICED, skipped_tests=3))


@pytest.mark.parametrize(
    ("output", "count"),
    [
        ("702 passed, 12 skipped in 2.1s", 12),
        ("Ran 5 tests in 0.1s\n\nOK (skipped=2)", 2),
        ("Tests: 4 skipped, 10 passed, 14 total", 4),
        ("702 passed in 2.1s", 0),
    ],
)
def test_skipped_tests_are_read_from_the_summary(output, count):
    assert RunResult(0, 1.0, output).skipped_tests == count


@pytest.mark.parametrize(
    ("path", "hint"), [("m.py", "PYTHONPATH=src"), ("m.rs", "leave out the package or feature")]
)
def test_files_that_no_test_loads_get_a_hint_for_their_language(path, hint):
    probe = Probe(path, "revert", "1", "remove 1 line", "+x\n", b"")
    results = [ProbeResult(probe, NOT_LOADED)]
    assert hint in as_text(Report("a", "b", "test", 1.0, results, []))


def test_diff_cannot_break_out_of_the_markdown_fence():
    text = as_markdown(report(UNNOTICED, diff="+```\n+# not a heading\n"))
    assert "````diff\n+```\n+# not a heading\n````" in text


def test_nothing_to_probe_is_said_in_words():
    assert as_text(report()) == "There is nothing in this change to probe."


def test_long_lines_are_shortened():
    text = as_text(report(UNNOTICED, diff=f"+{'x' * 5000}\n"))
    assert max(map(len, text.splitlines())) < 250


def test_long_diff_is_shortened():
    text = as_text(report(UNNOTICED, diff="+x\n" * 50))
    assert "... 37 more lines" in text
