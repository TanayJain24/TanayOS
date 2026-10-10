import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.fixture
def fake_claude(tmp_path):
    """An executable wrapper around fake_claude.py using this interpreter."""
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_claude.py'} \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n")
    git(repo, "add", "README.md")
    git(repo, "commit", "-q", "-m", "init")
    return repo


@pytest.fixture(autouse=True)
def _no_real_notifications(monkeypatch):
    """Tests must never post real macOS notifications."""
    monkeypatch.setenv("TANAYOS_NOTIFY", "0")
    import tanayos_core.notify as notify

    def _refuse(cmd, timeout):
        raise AssertionError(f"a test tried to post a real notification: {cmd!r}")

    monkeypatch.setattr(notify, "_run", _refuse)
