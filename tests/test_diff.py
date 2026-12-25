import random

import pytest

from revertest.diff import Hunk, merge, parse_hunks, revert, revert_all
from revertest.git import changed_files, file_diff


def hunks_between(repo, old, new):
    base = repo.commit({"f.txt": old})
    head = repo.commit({"f.txt": new, "other": new + b"x"})
    file = next(f for f in changed_files(repo.path, base, head) if f.path == "f.txt")
    return parse_hunks(file_diff(repo.path, base, head, file))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"a\nb\nc\n", b"a\nB\nc\n"),
        (b"a\nb\nc\n", b"b\nc\n"),
        (b"a\nb\nc\n", b"a\nb\n"),
        (b"b\n", b"a\nb\nc\n"),
        (b"a\nb", b"a\nb\n"),
        (b"a\nb\n", b"a\nb"),
        (b"a\nb", b"a\nb\nc"),
        (b"-- a\n++ b\n", b"-- c\n++ d\n@@ -1 +1 @@\n"),
        (b"a\r\nb\r\n", b"a\r\nc\r\n"),
        (b"a\rb\n", b"a\rc\n"),
        (b"\xff\xfe\n", b"\xff\xfd\n"),
    ],
)
def test_undoing_every_hunk_restores_the_old_file(repo, old, new):
    assert revert_all(new, hunks_between(repo, old, new)) == old


def test_undoing_every_hunk_restores_random_files(repo):
    rng = random.Random(7)
    for _ in range(25):
        old = b"".join(b"%d\n" % rng.randrange(6) for _ in range(rng.randrange(1, 30)))
        new = b"".join(line for line in old.splitlines(True) if rng.random() > 0.2) + b"end\n"
        assert revert_all(new, hunks_between(repo, old, new)) == old


def test_undoing_one_hunk_leaves_the_others_alone(repo):
    old, new = b"1\n2\n3\n4\n5\n", b"one\n2\n3\n4\nfive\n"
    first, second = hunks_between(repo, old, new)
    assert revert(new, first) == b"1\n2\n3\n4\nfive\n"
    assert revert(new, second) == b"one\n2\n3\n4\n5\n"


def test_merge_takes_in_the_lines_between(repo):
    old, new = b"1\n2\n3\n4\n", b"one\n2\n3\nfour\n"
    first, second = hunks_between(repo, old, new)
    joined = merge(new, first, second)
    assert joined.new_lines == (b"one\n", b"2\n", b"3\n", b"four\n")
    assert revert(new, joined) == old
    assert joined.as_diff() == "-1\n+one\n 2\n 3\n-4\n+four\n"


def test_revert_refuses_content_that_does_not_match():
    with pytest.raises(ValueError, match="does not match"):
        revert(b"x\n", Hunk(1, 1, (b"a\n",), (b"b\n",)))


def test_the_users_own_diff_settings_do_not_matter(repo):
    old, new = b"1\n2\n3\n4\n5\n", b"one\n2\n3\n4\nfive\n"
    for name, value in {
        "diff.interHunkContext": "9",
        "diff.context": "5",
        "diff.noprefix": "true",
        "color.diff": "always",
        "diff.external": "false",
    }.items():
        repo.git("config", name, value)
    assert revert_all(new, hunks_between(repo, old, new)) == old
