"""Ship workflow: pre-flight, queue, checks, dev server, push/promote — all against a tmp bare remote.
Never touches the real Pantheon repo; the agent is the fake claude binary from agent-manager tests."""
import json
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FAKE_CLAUDE = Path(__file__).resolve().parents[2] / "agent-manager" / "tests" / "fake_claude.py"


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(fn, timeout=30.0, interval=0.1):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"condition not met; last={last!r}")


@pytest.fixture()
def ship_env(env, tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True, capture_output=True)
    git(seed, "checkout", "-q", "-b", "main")
    (seed / "README.md").write_text("hello\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "init")
    git(seed, "push", "-q", "origin", "main")
    git(seed, "push", "-q", "origin", "main:staging")

    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    git(work, "checkout", "-q", "-b", "staging", "--track", "origin/staging")
    git(work, "config", "user.email", "agent@t")
    git(work, "config", "user.name", "agent")

    port = free_port()
    exe = tmp_path / "bin" / "claude"
    exe.parent.mkdir()
    exe.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE_CLAUDE} \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    monkeypatch.setenv("FAKE_CLAUDE_COMMIT", "1")
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(tmp_path / "argv.json"))
    monkeypatch.setenv("TANAYOS_NO_OPEN", "1")

    def write_cfg(checks=("echo lint-ok", "true"), open_local=True):
        cfg = {
            "id": "shipdemo", "name": "ShipDemo", "path": str(work), "aliases": ["shipdemo"],
            "development": {"command": f"{sys.executable} -m http.server {port} --bind 127.0.0.1", "port": port},
            "ship": {
                "use_worktree": False, "branch": "staging", "pull_before_start": True, "checks": list(checks),
                "open_local_after": open_local, "push_command": "git push origin staging",
                "promote_command": "git push origin origin/staging:main", "promote_label": "Promote",
            },
        }
        (env["projects"] / "shipdemo.yaml").write_text(json.dumps(cfg))  # JSON is valid YAML

    write_cfg()
    return {**env, "remote": remote, "seed": seed, "work": work, "port": port, "claude": exe,
            "argv": tmp_path / "argv.json", "write_cfg": write_cfg}


def make_client(ship_env):
    from tanayos_agents import AgentSettings, build_agent_manager
    from tanayos_orchestrator.app import app

    c = TestClient(app)
    c.__enter__()
    orch = c.app.state.orch
    orch.agent_manager = build_agent_manager(orch.bus, ship_env["data"],
                                             AgentSettings(claude_bin=str(ship_env["claude"])))
    opened: list[str] = []
    orch.devservers.opener = opened.append
    orch.ship.server_timeout_s = 20
    return c, opened


@pytest.fixture()
def sclient(ship_env):
    c, opened = make_client(ship_env)
    c.opened = opened
    try:
        yield c
    finally:
        c.__exit__(None, None, None)


def ship(c):
    return c.get("/api/projects/shipdemo/ship").json()


def test_preflight_refuses_wrong_branch(sclient, ship_env):
    git(ship_env["work"], "checkout", "-q", "main")
    st = ship(sclient)
    assert st["branch"] == "staging" and st["current_branch"] == "main"

    r = sclient.post("/api/agents", json={"project_id": "shipdemo", "prompt": "do things"})
    assert r.status_code == 409, r.text
    assert "requires `staging`" in r.json()["detail"]
    st = ship(sclient)
    assert st["stage"] == "failed"
    assert st["steps"][0]["name"] == "branch" and st["steps"][0]["status"] == "failed"
    assert git(ship_env["work"], "rev-parse", "--abbrev-ref", "HEAD") == "main"  # never auto-checkout
    assert not ship_env["argv"].exists()  # claude never ran


def test_full_flow_pull_checks_server_push_promote(sclient, ship_env):
    work, seed, remote = ship_env["work"], ship_env["seed"], ship_env["remote"]
    # someone else pushed to staging -> pre-flight must fast-forward
    git(seed, "checkout", "-q", "-b", "staging", "origin/staging")
    (seed / "upstream.txt").write_text("from upstream\n")
    git(seed, "add", ".")
    git(seed, "commit", "-q", "-m", "upstream change")
    git(seed, "push", "-q", "origin", "staging")

    r = sclient.post("/api/chat", json={"message": "/start shipdemo add hello.txt"})
    body = r.json()
    assert body["agent_id"], body
    assert "in place on `staging`" in body["content"] and "Nothing gets pushed" in body["content"]

    st = wait_for(lambda: (s := ship(sclient))["stage"] in ("ready_to_push", "failed", "checks_failed") and s)
    assert st["stage"] == "ready_to_push", st
    steps = {s["name"]: s for s in st["steps"]}
    assert steps["branch"]["status"] == "ok"
    assert steps["pull"]["status"] == "ok"
    assert (work / "upstream.txt").exists()
    assert steps["agent"]["status"] == "ok"
    assert steps["echo lint-ok"]["status"] == "ok" and "lint-ok" in steps["echo lint-ok"]["detail"]
    assert steps["true"]["status"] == "ok"
    assert steps["dev server"]["status"] == "ok", steps["dev server"]
    url = f"http://localhost:{ship_env['port']}"
    assert st["local_url"] == url and sclient.opened == []  # never auto-opens
    assert st["ready_notice"] is True
    acts = sclient.get("/api/activity", params={"limit": 500, "project_id": "shipdemo"}).json()
    assert any(e["type"] == "server.started" and e["data"]["url"] == url for e in acts)
    st = sclient.post("/api/projects/shipdemo/ship/ack").json()
    assert st["ready_notice"] is False and ship(sclient)["ready_notice"] is False
    assert st["commits_ahead"] == 1 and st["can_push"] is True and st["can_promote"] is False

    # the agent ran in the folder itself, with the in-place workspace note
    argv = json.loads(ship_env["argv"].read_text())
    assert Path(argv["cwd"]).resolve() == work.resolve()
    prompt = argv["argv"][-1]
    assert "## Workspace" in prompt and "`staging`" in prompt and "Do NOT push" in prompt and "CLAUDE.md" in prompt
    assert git(work, "rev-parse", "--abbrev-ref", "HEAD") == "staging"
    task = sclient.get("/api/tasks", params={"project_id": "shipdemo"}).json()[0]
    assert task["status"] == "DONE"

    # dev server is managed by TanayOS and survives the agent
    ds = sclient.get("/api/projects/shipdemo/dev-server").json()
    assert ds["running"] is True and ds["managed"] is True and ds["url"] == url

    remote_staging = lambda: git(remote, "rev-parse", "staging")  # noqa: E731
    before = remote_staging()
    # promote before push -> refused
    r = sclient.post("/api/projects/shipdemo/ship/promote", json={"confirm": True, "verified_staging": True})
    assert r.status_code == 409 and "push `staging` first" in r.json()["detail"]
    # push without confirm -> 400, nothing pushed
    assert sclient.post("/api/projects/shipdemo/ship/push").status_code == 400
    assert sclient.post("/api/projects/shipdemo/ship/push", json={"confirm": False}).status_code == 400
    assert remote_staging() == before

    r = sclient.post("/api/projects/shipdemo/ship/push", json={"confirm": True})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["stage"] == "pushed" and st["can_promote"] is True and st["commits_ahead"] == 0
    assert remote_staging() == git(work, "rev-parse", "HEAD")
    # pushing again: stage is no longer ready_to_push
    assert sclient.post("/api/projects/shipdemo/ship/push", json={"confirm": True}).status_code == 409

    # promote needs verified_staging too
    r = sclient.post("/api/projects/shipdemo/ship/promote", json={"confirm": True})
    assert r.status_code == 400
    main_before = git(remote, "rev-parse", "main")
    assert main_before != remote_staging()
    r = sclient.post("/api/projects/shipdemo/ship/promote", json={"confirm": True, "verified_staging": True})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["stage"] == "promoted", st
    assert git(remote, "rev-parse", "main") == remote_staging()  # fast-forwarded
    assert git(remote, "merge-base", "--is-ancestor", main_before, "main") == ""  # no history rewritten
    assert "same as origin/staging" in st["steps"][-1]["detail"]

    # dev server stop: TanayOS started it, so it may stop it
    r = sclient.post("/api/projects/shipdemo/dev-server/stop").json()
    assert r["running"] is False


def test_checks_fail_blocks_push(ship_env):
    ship_env["write_cfg"](checks=["echo first-ok", "echo broken-lint; false", "echo never"], open_local=False)
    c, _ = make_client(ship_env)
    try:
        r = c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "break it"})
        assert r.status_code == 200, r.text
        st = wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "checks_failed", "failed") and s)
        assert st["stage"] == "checks_failed", st
        steps = {s["name"]: s for s in st["steps"]}
        assert steps["echo first-ok"]["status"] == "ok"
        assert steps["echo broken-lint; false"]["status"] == "failed"
        assert "broken-lint" in steps["echo broken-lint; false"]["detail"]
        assert steps["echo never"]["status"] == "skipped"
        assert st["can_push"] is False and st["commits_ahead"] == 1
        r = c.post("/api/projects/shipdemo/ship/push", json={"confirm": True})
        assert r.status_code == 409 and "checks must pass" in r.json()["detail"]

        # re-run checks (still failing) goes through checking again
        r = c.post("/api/projects/shipdemo/ship/checks")
        assert r.status_code == 200 and r.json()["stage"] == "checking"
        wait_for(lambda: ship(c)["stage"] == "checks_failed")
    finally:
        c.__exit__(None, None, None)


def test_queue_one_session_per_folder(ship_env, monkeypatch):
    ship_env["write_cfg"](checks=["true"], open_local=False)
    c, _ = make_client(ship_env)
    try:
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "sleep")
        r1 = c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "first (long)"})
        assert r1.status_code == 200, r1.text
        a1 = r1.json()["id"]
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
        r2 = c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "second"})
        assert r2.status_code == 202 and r2.json()["queued"] is True and r2.json()["position"] == 1
        r3 = c.post("/api/chat", json={"message": "/start shipdemo third"})
        assert "queued at position 2" in r3.json()["content"]
        st = ship(c)
        assert st["stage"] == "agent_running" and st["agent_id"] == a1 and st["queue"] == ["second", "third"]

        # stopping the first agent frees the folder; the queue drains one at a time
        assert c.post(f"/api/agents/{a1}/stop").status_code == 200
        st = wait_for(lambda: (s := ship(c))["stage"] == "ready_to_push" and not s["queue"] and s, timeout=60)
        agents = c.get("/api/agents", params={"project_id": "shipdemo"}).json()
        assert len(agents) == 3, [(a["id"], a["task"], a["status"], a["task_id"]) for a in agents]
        by_task = {a["task"]: a for a in agents}
        assert by_task["first (long)"]["status"] == "STOPPED"
        assert by_task["second"]["status"] == "COMPLETED" and by_task["third"]["status"] == "COMPLETED"
        # never two at once in the same folder: second finished before third started
        assert by_task["second"]["finished_at"] <= by_task["third"]["started_at"]
        assert st["commits_ahead"] == 2 and st["can_push"] is True
    finally:
        c.__exit__(None, None, None)


def test_ship_state_persists_and_hello(sclient, ship_env):
    with sclient.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["data"]["ship"]["shipdemo"]["branch"] == "staging"
        assert hello["data"]["ship"]["demo"]["branch"] is None  # in place by default, no branch rule
    detail = sclient.get("/api/projects/shipdemo").json()
    assert detail["ship"]["project_id"] == "shipdemo" and detail["ship"]["current_branch"] == "staging"
    assert (ship_env["data"] / "ship" / "shipdemo.json").exists()


def test_unsafe_push_commands_rejected():
    from tanayos_orchestrator.ship import unsafe_push_reason

    assert unsafe_push_reason("git push origin staging") is None
    assert unsafe_push_reason("git push origin origin/staging:main") is None
    for bad in ("git push -f origin staging", "git push --force origin staging",
                "git push --force-with-lease origin main", "git push origin +staging:main",
                "git push origin :main", "git push --delete origin main", "rm -rf /", "git push --mirror"):
        assert unsafe_push_reason(bad), bad


def test_devserver_leaves_user_server_alone(tmp_path):
    import asyncio

    from tanayos_core.models import CommandConfig, ProjectConfig
    from tanayos_orchestrator.devserver import DevServerManager, port_listening

    port = free_port()
    user = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=tmp_path)
    try:
        wait_for(lambda: port_listening(port), timeout=10)
        cfg = ProjectConfig(id="p", name="P", path=str(tmp_path),
                            development=CommandConfig(command="exit 1", port=port))
        opened = []
        mgr = DevServerManager(tmp_path / "data", opener=opened.append)

        async def main():
            info = await mgr.start(cfg)  # already listening -> not started by us
            assert info["running"] is True and info["managed"] is False
            ok, _ = await mgr.wait_ready(cfg, timeout=10)
            assert ok
            info = await mgr.stop(cfg)
            assert info["running"] is True  # untouched
            await mgr.shutdown()

        asyncio.run(main())
        assert user.poll() is None
    finally:
        user.terminate()
        user.wait(5)


def test_devserver_managed_start_stop(tmp_path):
    import asyncio

    from tanayos_core.models import CommandConfig, ProjectConfig
    from tanayos_orchestrator.devserver import DevServerManager, port_listening

    port = free_port()
    cfg = ProjectConfig(id="p", name="P", path=str(tmp_path),
                        development=CommandConfig(command=f"{sys.executable} -m http.server {port} --bind 127.0.0.1",
                                                  port=port))
    mgr = DevServerManager(tmp_path / "data")

    async def main():
        info = await mgr.start(cfg)
        assert info["managed"] is True and info["pid"]
        ok, detail = await mgr.wait_ready(cfg, timeout=20)
        assert ok, detail
        assert (await mgr.start(cfg))["pid"] == info["pid"]  # idempotent
        await mgr.stop(cfg)  # explicit stop kills the managed server
        assert not port_listening(port)

    asyncio.run(main())
    assert (tmp_path / "data" / "devservers" / "p.log").exists()


def test_non_git_folder_runs_in_place_without_git_steps(ship_env, monkeypatch):
    monkeypatch.delenv("FAKE_CLAUDE_COMMIT")
    c, _ = make_client(ship_env)  # `plain` project: not a git repo, empty ship config (like ROV)
    try:
        r = c.post("/api/agents", json={"project_id": "plain", "prompt": "write notes"})
        assert r.status_code == 200, r.text
        st = wait_for(lambda: (s := c.get("/api/projects/plain/ship").json())["stage"]
                      in ("idle", "ready_to_push", "failed", "checks_failed") and s)
        assert st["stage"] == "idle", st  # non-git: nothing to push
        steps = {s["name"]: s for s in st["steps"]}
        assert steps["branch"]["status"] == "skipped" and steps["pull"]["status"] == "skipped"
        assert steps["agent"]["status"] == "ok" and steps["commits"]["status"] == "skipped"
        assert st["current_branch"] is None and st["can_push"] is False
        r = c.post("/api/projects/plain/ship/push", json={"confirm": True})
        assert r.status_code == 409 and "push_command" in r.json()["detail"]
    finally:
        c.__exit__(None, None, None)


def test_no_branch_rule_uses_current_branch(ship_env):
    cfg = json.loads((ship_env["projects"] / "shipdemo.yaml").read_text())
    cfg["ship"].update(branch=None, pull_before_start=False, checks=[], open_local_after=False,
                       push_command="git push origin HEAD", promote_command=None)
    (ship_env["projects"] / "shipdemo.yaml").write_text(json.dumps(cfg))
    git(ship_env["work"], "checkout", "-q", "-b", "feature-x")
    git(ship_env["work"], "push", "-q", "origin", "feature-x")
    c, _ = make_client(ship_env)
    try:
        assert c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "x"}).status_code == 200
        st = wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "failed") and s)
        assert st["stage"] == "ready_to_push" and st["current_branch"] == "feature-x", st
        assert st["commits_ahead"] == 1 and st["can_push"] is True
        st = c.post("/api/projects/shipdemo/ship/push", json={"confirm": True}).json()
        assert st["stage"] == "pushed" and st["can_promote"] is False  # no promote configured
        assert git(ship_env["remote"], "rev-parse", "feature-x") == git(ship_env["work"], "rev-parse", "HEAD")
        r = c.post("/api/projects/shipdemo/ship/promote", json={"confirm": True, "verified_staging": True})
        assert r.status_code == 409
    finally:
        c.__exit__(None, None, None)


def test_refuses_when_another_claude_is_open_in_the_folder(sclient, ship_env):
    from tanayos_orchestrator.claude_procs import ClaudeProc
    orch = sclient.app.state.orch
    orch.ship.claude_procs_override = [ClaudeProc(99999, str(ship_env["work"]), "Tue Oct  6 21:53:12 2026")]
    try:
        r = sclient.post("/api/agents", json={"project_id": "shipdemo", "prompt": "do things"})
        assert r.status_code == 409, r.text
        assert "another Claude instance is already running" in r.json()["detail"]
        assert ship(sclient)["stage"] == "failed"
    finally:
        orch.ship.claude_procs_override = None
