"""Thin wrappers around the git command line, and throwaway worktrees."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

# If revertest runs inside a git hook, these point every git call at the wrong repository.
GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChangedFile:
    path: str
    old_path: str
    status: str  # A, M, D, R, ...
    is_regular: bool = True  # False for symbolic links and submodules


def git(repo: Path, *args: str, index: Path | None = None) -> bytes:
    env = {k: v for k, v in os.environ.items() if k not in GIT_LOCATION_VARS}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env)
    if result.returncode != 0:
        message = result.stderr.decode(errors="replace").strip()
        command = next(arg for arg in args if arg != "-c" and "=" not in arg)
        raise GitError(f"git {command} failed: {message}")
    return result.stdout


def repo_root(start: Path) -> Path:
    return Path(git(start, "rev-parse", "--show-toplevel").decode().rstrip("\n"))


def resolve(repo: Path, ref: str) -> str:
    try:
        output = git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    except GitError:
        raise GitError(f"there is no commit named {ref!r} here") from None
    return output.decode().strip()


def default_base(repo: Path) -> str:
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        try:
            resolve(repo, ref)
        except GitError:
            continue
        return ref
    raise GitError("could not guess a base branch; pass one, such as `revertest check main`")


def merge_base(repo: Path, base: str, head: str) -> str:
    base, head = resolve(repo, base), resolve(repo, head)
    try:
        return git(repo, "merge-base", base, head).decode().strip()
    except GitError:
        hint = "they share no history"
        if git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true":
            hint = (
                "this clone is shallow; fetch the whole history (in GitHub Actions, fetch-depth: 0)"
            )
        raise GitError(f"cannot compare {base[:9]} with {head[:9]}: {hint}") from None


def has_uncommitted(repo: Path) -> bool:
    return bool(git(repo, "status", "--porcelain"))


def snapshot_uncommitted(repo: Path) -> str:
    """Return a commit that holds the uncommitted changes, without touching the checkout.

    That is HEAD if there are none. New files count too, unless git ignores them, which is why this
    does not use `git stash create`.
    """
    with tempfile.TemporaryDirectory(prefix="revertest-") as folder:
        index = Path(folder) / "index"
        current = repo / git(repo, "rev-parse", "--git-path", "index").decode().rstrip("\n")
        if current.exists():
            shutil.copyfile(current, index)
        git(repo, "add", "--all", index=index)
        tree = git(repo, "write-tree", index=index).decode().strip()
    if tree == git(repo, "rev-parse", "HEAD^{tree}").decode().strip():
        return resolve(repo, "HEAD")
    # The commit is never on a branch, so it must not depend on the user's git identity.
    who = ["-c", "user.name=revertest", "-c", "user.email=revertest@localhost"]
    return git(repo, *who, "commit-tree", tree, "-p", "HEAD", "-m", "snapshot").decode().strip()


def changed_files(repo: Path, base: str, head: str) -> list[ChangedFile]:
    raw = git(repo, "diff", "--raw", "-z", "-M", base, head).decode(errors="surrogateescape")
    fields = iter(raw.split("\0"))
    files = []
    for entry in fields:  # ":100644 100644 bcd1234 0123456 M", then one path, or two if renamed
        if not entry:
            break
        _, new_mode, _, _, status = entry.split(" ")
        old = next(fields)
        new = next(fields) if status[0] in "RC" else old
        regular = new_mode.startswith("100") or status[0] == "D"
        files.append(ChangedFile(new, old, status[0], regular))
    return files


def file_diff(repo: Path, base: str, head: str, file: ChangedFile) -> bytes:
    paths = [file.path] if file.path == file.old_path else [file.old_path, file.path]
    literal = [f":(top,literal){p}" for p in paths]
    return git(
        repo, "diff", "-U0", "--inter-hunk-context=0", "-M", "--no-color", "--no-ext-diff",
        "--no-textconv", base, head, "--", *literal,
    )  # fmt: skip


@contextmanager
def worktree(repo: Path, commit: str) -> Iterator[Path]:
    """Check `commit` out into a temporary folder, and remove it afterwards."""
    parent = Path(tempfile.mkdtemp(prefix="revertest-"))
    tree = parent / repo.name
    try:
        # core.hooksPath: a post-checkout hook of the user's has no business running here.
        git(repo, "-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", "--quiet",
            str(tree), commit)  # fmt: skip
        yield tree
    finally:
        shutil.rmtree(parent, ignore_errors=True)
        git(repo, "worktree", "prune")
