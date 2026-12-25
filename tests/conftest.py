import subprocess
import sys

import pytest

from revertest.runner import Settings

PYTHON = f'"{sys.executable}"'


class Repo:
    """A real git repository in a temporary folder."""

    def __init__(self, path):
        self.path = path
        self.git("init", "--quiet", "--initial-branch=main")

    def git(self, *args):
        config = ["user.name=test", "user.email=test@example.com", "commit.gpgsign=false"]
        flags = [part for item in config for part in ("-c", item)]
        result = subprocess.run(
            ["git", *flags, *args], cwd=self.path, check=True, capture_output=True, text=True
        )
        return result.stdout.strip()

    def write(self, files):
        for name, content in files.items():
            target = self.path / name
            if content is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                target.write_bytes(content)
            else:
                target.write_text(content, encoding="utf-8")

    def commit(self, files):
        self.write(files)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "change")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return Repo(folder)


@pytest.fixture
def unittest_settings():
    return Settings(test_command=f"{PYTHON} -m unittest")
