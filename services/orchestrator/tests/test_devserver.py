"""Dev servers: survive orchestrator restarts, ensure -> starting -> ready, failure reporting, /launch validation.
Every server here is a tiny `python -m http.server` on a free port (never a real project's server)."""
import asyncio
import json
import os
import signal
import sys
import time

import pytest
from tanayos_core.models import CommandConfig, ProjectConfig
from test_ship import free_port, wait_for

from tanayos_orchestrator.app_helpers import resolve_launch
from tanayos_orchestrator.devserver import DevServerManager, pid_alive, port_listening


def http_cmd(port: int, delay: float = 0) -> str:
    serve = f"{sys.executable} -m http.server {port} --bind 127.0.0.1"
    return f"sleep {delay}; exec {serve}" if delay else serve


def cfg_for(tmp_path, command: str, port: int, **kw) -> ProjectConfig:
    return ProjectConfig(id="p", name="P", path=str(tmp_path), development=CommandConfig(command=command, port=port),
                         **kw)


async def settle(mgr: DevServerManager, cfg, path=None, timeout=30.0) -> list[str]:
    seen = []
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = await mgr.probe_status(cfg, path)
        seen.append(st["state"])
        if st["state"] in ("ready", "failed"):
            return seen
        await asyncio.sleep(0.2)
    raise AssertionError(f"never settled: {seen[-5:]}")


def test_survives_orchestrator_restart_and_is_readopted(tmp_path):
    port = free_port()
    cfg = cfg_for(tmp_path, http_cmd(port), port)
    data = tmp_path / "data"

    async def first_life():
        mgr = DevServerManager(data)
        info = await mgr.start(cfg)
        assert (await mgr.wait_probe(cfg, None, 20))["state"] == "ready"
        await mgr.shutdown()  # orchestrator shutdown: must NOT kill it
        return info["pid"]

    pid = asyncio.run(first_life())
    assert pid_alive(pid) and port_listening(port)
    saved = json.loads((data / "devservers" / "state.json").read_text())
    assert saved["p"]["pid"] == pid and saved["p"]["port"] == port and saved["p"]["command"] and saved["p"]["started_at"]

    async def second_life():
        mgr = DevServerManager(data)  # a fresh orchestrator re-adopts it
        st = mgr.status(cfg)
        assert st["managed"] is True and st["running"] is True and st["pid"] == pid and st["state"] == "running"
        assert st["uptime_s"] is not None
        assert (await mgr.ensure(cfg))["state"] == "ready"  # already serving: no restart
        assert (await mgr.stop(cfg))["running"] is False  # explicit Stop kills the adopted process group
        assert not port_listening(port)

    asyncio.run(second_life())
    wait_for(lambda: not pid_alive(pid), timeout=10)


def test_crashed_server_reports_not_running(tmp_path):
    port = free_port()
    cfg = cfg_for(tmp_path, http_cmd(port), port)

    async def main():
        mgr = DevServerManager(tmp_path / "data")
        info = await mgr.start(cfg)
        assert (await mgr.wait_probe(cfg, None, 20))["state"] == "ready"
        os.killpg(info["pid"], signal.SIGKILL)
        await asyncio.sleep(0.3)
        st = mgr.status(cfg)
        assert st["running"] is False and st["state"] == "crashed" and "log_tail" in st
        probe = await mgr.probe_status(cfg)
        assert probe["state"] == "failed"
        # a dead adopted entry is reported as crashed after a restart too
        assert DevServerManager(tmp_path / "data").status(cfg)["running"] is False

    asyncio.run(main())


def test_ensure_slow_start_goes_starting_then_ready(tmp_path):
    port = free_port()
    cfg = cfg_for(tmp_path, http_cmd(port, delay=2), port)
    (tmp_path / "page.html").write_text("hi")

    async def main():
        events = []

        async def publish(e):
            events.append(e)

        mgr = DevServerManager(tmp_path / "data", publish=publish)
        first = await mgr.ensure(cfg, "/page.html")
        assert first["state"] == "starting" and first["url"] == f"http://localhost:{port}/page.html"
        seen = await settle(mgr, cfg, "/page.html")
        assert seen[0] == "starting" and seen[-1] == "ready", seen
        assert (await mgr.ensure(cfg, "/page.html"))["state"] == "ready"
        types = [e.type for e in events]
        assert "server.started" in types
        statuses = [e.data["state"] for e in events if e.type == "devserver.status"]
        assert statuses[0] == "starting" and statuses[-1] == "ready"
        await mgr.stop(cfg)
        assert any(e.type == "server.stopped" for e in events)

    asyncio.run(main())


def test_ensure_fails_with_log_tail_when_command_exits(tmp_path):
    port = free_port()
    cfg = cfg_for(tmp_path, "echo boom-on-start; exit 3", port)

    async def main():
        mgr = DevServerManager(tmp_path / "data")
        assert (await mgr.ensure(cfg))["state"] in ("starting", "failed")
        await settle(mgr, cfg, timeout=10)
        st = await mgr.probe_status(cfg)
        assert st["state"] == "failed" and "boom-on-start" in st["log_tail"], st

    asyncio.run(main())


def test_ensure_rejects_paths_leaving_the_origin(tmp_path):
    port = free_port()
    cfg = cfg_for(tmp_path, http_cmd(port), port)

    async def main():
        mgr = DevServerManager(tmp_path / "data")
        for bad in ("//evil.com/x", "http://evil.com", "evil", "/\\evil.com"):
            with pytest.raises(ValueError):
                await mgr.ensure(cfg, bad)

    asyncio.run(main())


def test_resolve_launch_rejects_foreign_origins(tmp_path):
    cfg = cfg_for(tmp_path, "true", 3999, staging_url="https://staging.example.com",
                  review_origins=["https://preview.example.com"])
    assert resolve_launch(cfg, "/calendar?x=1", None) == ("local", "/calendar?x=1")
    assert resolve_launch(cfg, None, None) == ("local", None)
    assert resolve_launch(cfg, None, "http://localhost:3999/a/b?c=1#d") == ("local", "/a/b?c=1#d")
    assert resolve_launch(cfg, None, "http://127.0.0.1:3999") == ("local", None)
    assert resolve_launch(cfg, None, "https://staging.example.com/x") == ("remote", "https://staging.example.com/x")
    assert resolve_launch(cfg, None, "https://preview.example.com/") == ("remote", "https://preview.example.com/")
    for bad in ("https://evil.com", "http://localhost:4000/", "javascript:alert(1)", "//evil.com",
                "https://staging.example.com.evil.com/", "http://staging.example.com/"):
        with pytest.raises(ValueError):
            resolve_launch(cfg, None, bad)
    with pytest.raises(ValueError):
        resolve_launch(cfg, "//evil.com", None)


def test_ensure_and_status_endpoints(env, tmp_path):
    from fastapi.testclient import TestClient

    from tanayos_orchestrator.app import app

    port = free_port()
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("ok")
    (env["projects"] / "web.yaml").write_text(json.dumps({
        "id": "web", "name": "Web", "path": str(site), "staging_url": "https://staging.example.com",
        "development": {"command": http_cmd(port, delay=1), "port": port}}))

    with TestClient(app) as c:
        st = c.get("/api/projects/web/dev-server/status").json()
        assert st["state"] == "stopped"
        r = c.post("/api/projects/web/dev-server/ensure", json={"path": "/index.html"})
        assert r.status_code == 200 and r.json()["state"] == "starting", r.text
        ready = wait_for(lambda: (s := c.get("/api/projects/web/dev-server/status",
                                             params={"path": "/index.html"}).json())["state"] == "ready" and s,
                         timeout=30)
        assert ready["url"] == f"http://localhost:{port}/index.html"
        ds = c.get("/api/projects/web/dev-server").json()
        assert ds["running"] and ds["managed"] and ds["state"] == "running"

        r = c.post("/api/projects/web/dev-server/ensure", json={"url": "https://staging.example.com/a"})
        assert r.json() == {**r.json(), "state": "ready", "remote": True, "url": "https://staging.example.com/a"}
        assert c.post("/api/projects/web/dev-server/ensure", json={"url": "https://evil.com/"}).status_code == 400
        assert c.get("/api/projects/web/dev-server/status", params={"path": "//evil.com"}).status_code == 400
        assert c.post("/api/projects/nope/dev-server/ensure", json={}).status_code == 404

        r = c.post("/api/projects/web/dev-server/restart")
        assert r.status_code == 200 and r.json()["managed"] is True
        assert c.post("/api/projects/web/dev-server/stop").json()["running"] is False
        assert c.get("/api/projects/web/dev-server/status").json()["state"] == "stopped"
