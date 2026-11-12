import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path: Path, monkeypatch):
    data = tmp_path / "data"
    projects = tmp_path / "projects"
    skills = tmp_path / "skills"
    projects.mkdir()
    (skills / "demo").mkdir(parents=True)
    (skills / "demo" / "README.md").write_text("Demo skill: always run the tests.")

    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run(git + ["init", "-q"], cwd=repo, check=True)
    (repo / "a.txt").write_text("hi")
    subprocess.run(git + ["add", "."], cwd=repo, check=True)
    subprocess.run(git + ["commit", "-q", "-m", "initial commit"], cwd=repo, check=True)
    (repo / "b.txt").write_text("dirty")

    (projects / "demo.yaml").write_text(
        f"id: demo\nname: Demo\npath: {repo}\naliases: [demo, sandbox]\ndescription: Demo repo.\nskills: [demo, missing]\n"
    )
    (projects / "ghost.yaml").write_text(
        "id: ghost\nname: Ghost\npath: /definitely/not/here\naliases: [ghost]\ndescription: Missing path.\n"
    )
    plain = tmp_path / "plain"
    plain.mkdir()
    (projects / "plain.yaml").write_text(f"id: plain\nname: Plain\npath: {plain}\n")

    monkeypatch.setenv("TANAYOS_DATA_DIR", str(data))
    monkeypatch.setenv("TANAYOS_PROJECTS_DIR", str(projects))
    monkeypatch.setenv("TANAYOS_SKILLS_DIR", str(skills))
    monkeypatch.setenv("TANAYOS_FORCE_FALLBACKS", "1")
    # Existing agent tests inject a hermetic fake manager. Production defaults to false.
    monkeypatch.setenv("CLAUDE_ENABLED", "1")
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")  # nothing listens -> fast False
    return {"data": data, "projects": projects, "repo": repo}


@pytest.fixture()
def client(env):
    from tanayos_orchestrator.app import app

    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def _kill_test_dev_servers(tmp_path: Path):
    """Dev servers now outlive the orchestrator (by design), so kill whatever a test's managers recorded."""
    yield
    import json
    import os
    import signal

    for state in tmp_path.rglob("devservers/state.json"):
        try:
            entries = json.loads(state.read_text())
        except (OSError, ValueError):
            continue
        for e in entries.values():
            try:
                os.killpg(int(e["pid"]), signal.SIGKILL)
            except (KeyError, ValueError, ProcessLookupError, PermissionError):
                pass


@pytest.fixture(autouse=True)
def _no_real_notifications(monkeypatch):
    """Tests must never post real macOS notifications."""
    monkeypatch.setenv("TANAYOS_NOTIFY", "0")
    import tanayos_core.notify as notify

    def _refuse(cmd, timeout):
        raise AssertionError(f"a test tried to post a real notification: {cmd!r}")

    monkeypatch.setattr(notify, "_run", _refuse)
