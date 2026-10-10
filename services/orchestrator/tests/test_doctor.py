"""Doctor: core checks with fake probes, fixes, endpoints, critical-failure notifications, fallback publishing."""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tanayos_orchestrator.integrations import doctor, doctor_core as core
from tanayos_orchestrator.integrations.doctor_probes import Probes


class FakeProbes(Probes):
    """Programmable probes: commands by argv prefix, HTTP by URL substring."""

    def __init__(self) -> None:
        self.cmds: dict[str, tuple[int, str, str]] = {}
        self.urls: dict[str, tuple[int, object, int] | Exception] = {}
        self.posts: list[tuple[str, object]] = []
        self.spawned: list[list[str]] = []
        self.paths: set[str] = set()
        self.found: dict[str, str] = {}
        self.procs: list = []
        self.free = (100 * 1024 ** 3, 500 * 1024 ** 3)
        self.t = time.time()
        self.home_dir = Path("/nonexistent-home")

    def run(self, cmd, timeout=5.0):
        key = " ".join(cmd)
        for prefix, res in sorted(self.cmds.items(), key=lambda kv: -len(kv[0])):
            if key.startswith(prefix) or key.split("/")[-1].startswith(prefix):
                return res
        return 127, "", "not found"

    def spawn(self, cmd):
        self.spawned.append(cmd)
        return True

    def which(self, name):
        return self.found.get(name)

    async def http(self, method, url, *, json=None, headers=None, timeout=3.0):
        if method == "POST":
            self.posts.append((url, json))
        for frag, res in sorted(self.urls.items(), key=lambda kv: -len(kv[0])):
            if frag in url:
                if isinstance(res, Exception):
                    raise res
                return res
        raise httpx.ConnectError("refused")

    def disk_free(self, path):
        return self.free

    def exists(self, path):
        return str(path) in self.paths or Path(path).exists() and str(path).startswith("/tmp")

    def is_dir(self, path):
        return Path(path).expanduser().is_dir()

    def claude_processes(self):
        return self.procs

    def uid(self):
        return 501

    def home(self):
        return self.home_dir

    def now(self):
        return self.t


def _reset_router():
    from tanayos_router import answerer as ans
    from tanayos_router.gemini import reset_gemini_health
    from tanayos_router.ollama import reset_ollama_health
    ans.reset_fallbacks()
    reset_gemini_health()
    reset_ollama_health()


GOOD_TAGS = (200, {"models": [{"name": "qwen3:8b"}, {"name": "qwen2.5vl:7b"}]}, 5)


def healthy(fp: FakeProbes) -> FakeProbes:
    fp.found.update({"claude": "/bin/claude", "git": "/usr/bin/git", "gh": "/bin/gh", "docker": "/bin/docker",
                     "terminal-notifier": "/bin/terminal-notifier"})
    fp.cmds.update({
        "launchctl print gui/501/com.tanayos.orchestrator": (0, "\tstate = running\n\tpid = 11\n", ""),
        "launchctl print gui/501/com.tanayos.web": (0, "\tstate = running\n\tpid = 12\n", ""),
        "/bin/claude --version": (0, "2.1.296 (Claude Code)\n", ""),
        "security find-generic-password": (0, "", ""),
        "/bin/docker info": (0, "28.5.1\n", ""),
        "pgrep -f": (0, "123\n", ""),
        "/usr/bin/git --version": (0, "git version 2.56.0\n", ""),
        "/bin/gh auth status": (0, "  ✓ Logged in to github.com account tanay (keyring)\n", ""),
        "pmset -g": (0, " lowpowermode         0\n", ""),
        "memory_pressure": (0, "System-wide memory free percentage: 40%\n", ""),
        "sysctl vm.swapusage": (0, "vm.swapusage: total = 2048.00M  used = 100.00M  free = 1948.00M\n", ""),
    })
    fp.urls.update({
        "127.0.0.1:4200/api/health": (200, {"ok": True}, 3),
        "127.0.0.1:4100/": (200, "<html>", 40),
        "/api/tags": GOOD_TAGS,
        "/api/ps": (200, {"models": [{"name": "qwen3:8b", "size": 5_600_000_000}]}, 3),
        "/api/chat": (200, {"message": {"content": "ok"}, "load_duration": 0}, 900),
    })
    return fp


@pytest.fixture(autouse=True)
def _models_env(monkeypatch):
    """Hermetic model names / keys (the real .env is read by load_settings)."""
    monkeypatch.setenv("LOCAL_MODEL", "qwen3:8b")
    monkeypatch.setenv("LOCAL_VISION_MODEL", "qwen2.5vl:7b")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("TANAYOS_WEB_URL", raising=False)
    monkeypatch.delenv("ORCHESTRATOR_PORT", raising=False)


@pytest.fixture()
def fp(monkeypatch):
    p = healthy(FakeProbes())
    monkeypatch.setattr(core, "PROBES", p)
    from tanayos_orchestrator import integrations

    async def no_integration_checks(orch):  # other integrations' doctor() may touch the network; tested separately
        return []
    monkeypatch.setattr(integrations, "doctor_checks", no_integration_checks)
    _reset_router()
    core.reset_state()
    doctor._LAST.clear()
    yield p
    _reset_router()
    core.reset_state()
    doctor._LAST.clear()


def by_id(res) -> dict:
    return {c["id"]: c for c in res["checks"]}


def orch_of(client):
    return client.app.state.orch


# ------------------------------------------------------------------ endpoint + healthy machine

def test_checks_endpoint_healthy(client, fp, env):
    fp.paths.add(str(env["repo"]))
    r = client.get("/api/integrations/doctor/checks?fast=1")
    assert r.status_code == 200
    res = r.json()
    assert res["fast"] is True and set(res["summary"]) == {"ok", "warn", "fail"}
    c = by_id(res)
    for cid in ("api", "web", "launchagents", "ollama_running", "ollama_model", "ollama_vision", "claude_cli",
                "docker", "git", "notifications", "disk", "memory", "low_power", "db", "extension",
                "claude_sessions", "model_fallback", "gemini", "ollama_speed"):
        assert cid in c, cid
        assert set(c[cid]) >= {"id", "name", "group", "status", "ok", "detail", "fix", "critical"}
    for cid in ("api", "web", "launchagents", "ollama_running", "ollama_model", "claude_cli", "docker", "git",
                "low_power", "memory", "disk"):
        assert c[cid]["status"] == "ok", (cid, c[cid])
    assert c["api"]["critical"] and c["ollama_running"]["critical"] and c["claude_cli"]["critical"]
    assert c["git"]["detail"].endswith("as tanay")
    assert "2.1.296" in c["claude_cli"]["detail"]
    # test env runs on fallbacks -> components fail; ghost project folder missing -> warn
    assert c["components"]["status"] == "fail"
    assert c["projects"]["status"] == "warn" and "Ghost" in c["projects"]["detail"]
    # fast mode: no live Gemini request, no Ollama chat
    assert not fp.posts
    # groups are known
    assert {x["group"] for x in res["checks"]} <= set(res["groups"])


def test_status_endpoint_summarizes(client, fp):
    fp.urls["/api/tags"] = httpx.ConnectError("down")
    s = client.get("/api/integrations/doctor/status").json()
    assert s["level"] == "fail"
    assert any(p["id"] == "ollama_running" for p in s["problems"])
    assert s["falling_back"] is False


# ------------------------------------------------------------------ individual failures

def run_core(client, fast=True):
    return {c["id"]: c for c in asyncio.run(core.run_core(orch_of(client), fast=fast))}


def test_ollama_down_offers_start(client, fp):
    fp.urls["/api/tags"] = httpx.ConnectError("refused")
    fp.paths.add("/Applications/Ollama.app")
    c = run_core(client)
    assert c["ollama_running"]["status"] == "fail"
    assert c["ollama_running"]["fix"] == {"label": "Start Ollama", "command": "open -a Ollama", "action": True}
    assert c["ollama_model"]["status"] == "warn"


def test_model_not_pulled_offers_pull(client, fp):
    fp.urls["/api/tags"] = (200, {"models": [{"name": "llama3:8b"}]}, 3)
    c = run_core(client)
    assert c["ollama_model"]["status"] == "fail" and c["ollama_model"]["fix"]["action"] is True
    assert c["ollama_model"]["fix"]["command"] == "ollama pull qwen3:8b"
    assert c["ollama_vision"]["status"] == "warn"


def test_launchagents_not_installed_is_warn_with_command(client, fp):
    fp.cmds["launchctl print gui/501/com.tanayos.web"] = (113, "", "Could not find service")
    c = run_core(client)
    assert c["launchagents"]["status"] == "warn"
    assert c["launchagents"]["fix"] == {"label": "Install the LaunchAgents", "command": "scripts/service.sh install",
                                        "action": False}


def test_launchagent_loaded_not_running_fails(client, fp):
    fp.cmds["launchctl print gui/501/com.tanayos.web"] = (0, "\tstate = not running\n", "")
    assert run_core(client)["launchagents"]["status"] == "fail"


def test_claude_missing_and_logged_out(client, fp):
    del fp.found["claude"]
    assert run_core(client)["claude_cli"]["status"] == "fail"
    fp.found["claude"] = "/bin/claude"
    fp.cmds["security find-generic-password"] = (44, "", "not found")
    c = run_core(client)["claude_cli"]
    assert c["status"] == "warn" and "/login" in c["fix"]["command"]


def test_claude_logged_in_via_claude_json(client, fp, tmp_path):
    fp.home_dir = tmp_path
    (tmp_path / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "t@x.com"}}))
    fp.cmds["security find-generic-password"] = (44, "", "")
    assert run_core(client)["claude_cli"]["detail"].endswith("logged in as t@x.com")


def test_low_power_memory_disk_warnings(client, fp):
    fp.cmds["pmset -g"] = (0, " lowpowermode         1\n", "")
    fp.cmds["memory_pressure"] = (0, "System-wide memory free percentage: 9%\n", "")
    fp.cmds["sysctl vm.swapusage"] = (0, "vm.swapusage: total = 8192.00M  used = 7277.19M  free = 914.81M\n", "")
    fp.free = (5 * 1024 ** 3, 500 * 1024 ** 3)
    c = run_core(client)
    assert c["low_power"]["status"] == "warn" and "3×" in c["low_power"]["detail"]
    assert c["memory"]["status"] == "warn" and "swap 7.1 GB" in c["memory"]["detail"]
    assert "qwen3:8b" in c["memory"]["detail"]
    assert c["disk"]["status"] == "warn"
    fp.free = (1 * 1024 ** 3, 500 * 1024 ** 3)
    assert run_core(client)["disk"]["status"] == "fail"


def test_docker_fast_and_full(client, fp):
    fp.cmds["pgrep -f"] = (1, "", "")
    fp.paths.add("/Applications/Docker.app")
    c = run_core(client)["docker"]
    assert c["status"] == "warn" and c["fix"]["action"] is True
    fp.cmds["/bin/docker info"] = (1, "", "Cannot connect")
    assert run_core(client, fast=False)["docker"]["status"] == "warn"
    fp.cmds["/bin/docker info"] = (0, "28.5.1\n", "")
    assert run_core(client, fast=False)["docker"]["detail"] == "Engine 28.5.1 running"


def test_gh_not_logged_in(client, fp):
    fp.cmds["/bin/gh auth status"] = (1, "", "You are not logged into any GitHub hosts")
    c = run_core(client)["git"]
    assert c["status"] == "warn" and c["fix"]["command"] == "gh auth login"


def test_extension_seen_and_stale(client, fp):
    core.STARTED_AT = fp.t - 3600
    assert run_core(client)["extension"]["status"] == "warn"
    core._EXT["last"] = fp.t - 30
    c = run_core(client)["extension"]
    assert c["status"] == "ok" and "30s ago" in c["detail"]
    core._EXT["last"] = fp.t - 3600
    assert run_core(client)["extension"]["status"] == "warn"


def test_extension_filter_counts_review_requests(fp):
    import logging
    f = doctor._ExtensionSeen()
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:1", "GET", "/api/review/origins", "1.1", 200), None)
    assert f.filter(rec) is True
    assert core._EXT["count"] == 1 and core._EXT["last"]


def test_db_backups(client, fp, env):
    orch = orch_of(client)
    c = run_core(client)["db"]
    assert c["status"] == "warn" and "no backups" in c["detail"] and c["fix"]["action"]
    res = asyncio.run(core.fix_backup_db(orch, "db"))
    assert res["ok"] is True
    files = list((Path(orch.settings.data_dir) / "backups").glob("tanayos-*.db"))
    assert len(files) == 1
    assert sqlite3.connect(files[0]).execute("select count(*) from sqlite_master").fetchone()[0] > 0
    fp.t = time.time()
    assert run_core(client)["db"]["status"] == "ok"


def test_external_claude_sessions(client, fp, env):
    fp.procs = [SimpleNamespace(pid=77, cwd=str(env["repo"]) + "/src", started="")]
    c = run_core(client)["claude_sessions"]
    assert c["status"] == "warn" and "Demo (pid 77)" in c["detail"]
    fp.procs = [SimpleNamespace(pid=78, cwd="/tmp/elsewhere", started="")]
    assert run_core(client)["claude_sessions"]["status"] == "ok"


def test_a_crashing_check_doesnt_break_the_run(client, fp, monkeypatch):
    async def boom(ctx):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(core, "CORE_CHECKS", [boom, core.check_disk])
    c = run_core(client)
    assert c["boom"]["status"] == "warn" and "kaboom" in c["boom"]["detail"]
    assert c["disk"]["status"] == "ok"


# ------------------------------------------------------------------ gemini

def _gem_orch(client, monkeypatch, models="gemini-3.5-flash,gemini-3.8-flash"):
    orch = orch_of(client)
    monkeypatch.setattr(orch.settings, "gemini_api_key", "k")
    monkeypatch.setattr(orch.settings, "gemini_model", models)
    monkeypatch.setitem(orch.settings.env, "GEMINI_API_KEY", "k")
    monkeypatch.setitem(orch.settings.env, "GEMINI_MODEL", models)
    return orch


def test_gemini_no_key(client, fp):
    c = run_core(client)["gemini"]
    assert c["status"] == "warn" and "GEMINI_API_KEY" in c["detail"]


def test_gemini_live_test_reports_answering_model_and_caches(client, fp, monkeypatch):
    orch = _gem_orch(client, monkeypatch)
    fp.urls["gemini-3.5-flash:generateContent"] = (503, {"error": {"message": "overloaded"}}, 400)
    fp.urls["gemini-3.8-flash:generateContent"] = (200, {"candidates": []}, 300)
    c = asyncio.run(core.check_gemini(core.Ctx(orch, False)))
    assert c["status"] == "warn" and c["answered_by"] == "gemini-3.8-flash"
    assert "gemini-3.5-flash overloaded (503) → answered by gemini-3.8-flash" in c["detail"]
    n = len(fp.posts)
    c2 = asyncio.run(core.check_gemini(core.Ctx(orch, False)))  # cached 10 min
    assert len(fp.posts) == n and "tested" in c2["detail"]
    fp.t += core.GEMINI_TTL_S + 1
    asyncio.run(core.check_gemini(core.Ctx(orch, False)))
    assert len(fp.posts) == n + 2
    # the router's health saw it too
    from tanayos_router.answerer import provider_health
    assert provider_health()["gemini"]["gemini-3.5-flash"]["status"] == "overloaded"


def test_gemini_bad_key_fails(client, fp, monkeypatch):
    orch = _gem_orch(client, monkeypatch)
    fp.urls["generateContent"] = (400, {"error": {"message": "API key not valid"}}, 100)
    c = asyncio.run(core.check_gemini(core.Ctx(orch, False)))
    assert c["status"] == "fail" and len(fp.posts) == 1  # stops after a key error


def test_gemini_fast_mode_tests_once_then_reuses(client, fp, monkeypatch):
    orch = _gem_orch(client, monkeypatch)
    fp.urls["generateContent"] = (200, {"candidates": []}, 120)
    c = asyncio.run(core.check_gemini(core.Ctx(orch, True)))
    assert c["status"] == "ok" and len(fp.posts) == 1 and c["fix"]["action"]
    fp.t += core.GEMINI_TTL_S * 3  # stale, but fast mode never re-tests
    c = asyncio.run(core.check_gemini(core.Ctx(orch, True)))
    assert len(fp.posts) == 1 and "tested 30 min ago" in c["detail"]


def test_retest_fix(client, fp, monkeypatch):
    _gem_orch(client, monkeypatch)
    fp.urls["generateContent"] = (200, {"candidates": []}, 120)
    r = client.post("/api/integrations/doctor/fix/gemini").json()
    assert r["ok"] is True and "gemini-3.5-flash answered" in r["message"]


# ------------------------------------------------------------------ fixes

def test_fix_unknown_404(client, fp):
    assert client.post("/api/integrations/doctor/fix/launchagents").status_code == 404


def test_fix_start_ollama_uses_app(client, fp):
    fp.paths.add("/Applications/Ollama.app")
    r = client.post("/api/integrations/doctor/fix/ollama_running").json()
    assert fp.spawned == [["open", "-a", "Ollama"]] and r["ok"] is True


def test_fix_start_ollama_brew(client, fp, monkeypatch):
    fp.found["brew"] = "/opt/homebrew/bin/brew"
    fp.cmds["/opt/homebrew/bin/brew services start ollama"] = (0, "", "")
    r = client.post("/api/integrations/doctor/fix/ollama_running").json()
    assert r["ok"] is True and "brew services start ollama" in r["message"] and not fp.spawned


def test_fix_pull_model_runs_in_background(client, fp):
    fp.urls["/api/pull"] = (200, {"status": "success"}, 10)
    r = client.post("/api/integrations/doctor/fix/ollama_model").json()
    assert r["ok"] is True and "Pulling qwen3:8b" in r["message"]

    async def settle():
        for _ in range(20):
            if core._PULLS.get("qwen3:8b", {}).get("state") == "done":
                return True
            await asyncio.sleep(0.01)
        return False
    # the background task ran on the TestClient loop; give it a moment if needed
    assert any(u.endswith("/api/pull") for u, _ in fp.posts) or asyncio.run(settle())


def test_fix_test_notification(client, fp):
    orch = orch_of(client)
    sent = []
    orch.notifier.sender = lambda *a, **k: sent.append((a, k)) or True
    r = client.post("/api/integrations/doctor/fix/notifications").json()
    assert "message" in r and len(sent) == 1


def test_fix_docker(client, fp):
    fp.paths.add("/Applications/Docker.app")
    r = client.post("/api/integrations/doctor/fix/docker").json()
    assert r["ok"] and fp.spawned == [["open", "-a", "Docker"]]


# ------------------------------------------------------------------ integrations' doctor()

def test_integration_results_are_normalized(client, fp, monkeypatch):
    from tanayos_orchestrator import integrations

    async def fake_checks(orch):
        return [{"name": "Todoist token", "ok": False, "detail": "missing", "fix": "add TODOIST_TOKEN", "source": "todoist"},
                {"name": "Calendar", "ok": True, "detail": "3 calendars", "source": "google"},
                {"name": "Slow sync", "ok": True, "status": "warn", "detail": "1h behind", "source": "gmail"}]
    monkeypatch.setattr(integrations, "doctor_checks", fake_checks)
    res = client.get("/api/integrations/doctor/checks?fast=1").json()
    c = by_id(res)
    t = c["todoist.todoist_token"]
    assert t["status"] == "fail" and t["group"] == "Integrations" and t["source"] == "todoist"
    assert t["fix"] == {"label": "How to fix", "command": "add TODOIST_TOKEN", "action": False}
    assert c["google.calendar"]["status"] == "ok" and c["gmail.slow_sync"]["status"] == "warn"


# ------------------------------------------------------------------ notifications

def test_notify_only_new_critical_failures(client, fp):
    orch = orch_of(client)
    sent = []
    orch.notifier.sender = lambda title, msg, **k: sent.append(title) or True
    res = {"checks": [
        core.check("ollama_running", "Ollama running", "Models", "fail", "down"),
        core.check("disk", "Disk space", "Machine", "fail", "full"),  # not critical
    ]}
    assert doctor.notify_critical(orch, res) == ["ollama_running"]
    assert doctor.notify_critical(orch, res) == []  # deduped
    assert sent == ["TanayOS · Ollama running is down"]
    # persisted across restarts
    assert json.loads((Path(orch.settings.data_dir) / "doctor_state.json").read_text())["notified_failing"] == ["ollama_running"]
    # recovers, then fails again -> notifies again
    doctor.notify_critical(orch, {"checks": [core.check("ollama_running", "Ollama running", "Models", "ok", "up")]})
    assert doctor.notify_critical(orch, res) == ["ollama_running"]


def test_notify_respects_disabled(client, fp):
    orch = orch_of(client)
    sent = []
    orch.notifier.sender = lambda *a, **k: sent.append(a) or True
    orch.notifier.settings.update(enabled=False)
    res = {"checks": [core.check("claude_cli", "Claude Code CLI", "Tools", "fail", "missing")]}
    assert doctor.notify_critical(orch, res) == [] and sent == []


# ------------------------------------------------------------------ fallback events

def test_fallback_events_publish_on_bus_and_models_endpoint(client, fp):
    from tanayos_router import answerer as ans
    ans.reset_fallbacks()
    orch = orch_of(client)
    seen = []

    async def collect(e):
        seen.append(e)

    unsub = orch.bus.subscribe(collect)
    ev = {"id": "fb-1", "at": "2026-10-09T00:00:00+00:00", "ts": time.time(), "preferred": "gemini",
          "from": "gemini-3.5-flash", "to": "qwen3:8b", "provider": "ollama:qwen3:8b",
          "reason": "gemini-3.5-flash overloaded (503)",
          "note": "gemini-3.5-flash overloaded (503) → answered by local Qwen (qwen3:8b)", "failures": [],
          "published": False}

    async def go():
        await doctor.publish_fallback(orch, ev)
        await asyncio.sleep(0.05)
    asyncio.run(go())
    unsub()
    assert seen and seen[0].data["note"].startswith("gemini-3.5-flash overloaded")
    assert seen[0].type == "model.fallback" or seen[0].data.get("event") == "model.fallback"
    assert "ts" not in seen[0].data and "published" not in seen[0].data

    ans.FALLBACK_EVENTS.append(dict(ev))
    m = client.get("/api/integrations/doctor/models").json()
    assert m["falling_back"] is True and m["fallback"]["to"] == "qwen3:8b"
    assert set(m["configured"]) == {"gemini", "local", "gemini_key"}
    c = run_core(client)["model_fallback"]
    assert c["status"] == "warn" and "answered by local Qwen" in c["detail"]
    s = client.get("/api/integrations/doctor/status").json()
    assert s["falling_back"] is True and s["level"] in ("warn", "fail")
    ans.reset_fallbacks()
    # the activity feed still reads back fine (event type must validate)
    assert client.get("/api/activity").status_code == 200


def test_start_publishes_buffered_events_then_loops(client, fp, monkeypatch):
    from tanayos_router import answerer as ans
    ans.reset_fallbacks()
    orch = orch_of(client)
    ans.FALLBACK_EVENTS.append({"id": "fb-2", "at": "x", "ts": time.time(), "note": "n", "preferred": "gemini",
                                "published": False})
    published, runs = [], []

    async def fake_publish(o, e):
        published.append(e["id"])

    async def fake_run(o, fast=True):
        runs.append(fast)
        return {"checks": []}
    monkeypatch.setattr(doctor, "publish_fallback", fake_publish)
    monkeypatch.setattr(doctor, "run_checks", fake_run)
    monkeypatch.setattr(doctor, "INITIAL_DELAY_S", 0)
    monkeypatch.setattr(doctor, "INTERVAL_S", 0.01)

    async def go():
        t = asyncio.create_task(doctor.start(orch))
        await asyncio.sleep(0.05)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(go())
    assert published == ["fb-2"] and len(runs) >= 2 and all(runs)
    assert ans.add_fallback_listener  # listener removed on cancel
    assert not ans._LISTENERS
    ans.reset_fallbacks()
