"""deploys integration: GitHub client (conditional requests, rate limit), monitor (pushes, merges, deploys, checks,
notification dedupe), local git awareness, REST, chat, briefing, doctor. GitHub is mocked with httpx.MockTransport."""
from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tanayos_orchestrator.integrations import deploys, deploys_git
from tanayos_orchestrator.integrations.deploys_github import GitHubClient, NotAuthed, RateLimited, parse_repo
from tanayos_orchestrator.integrations.deploys_monitor import DeployMonitor, Tracked
from tanayos_orchestrator.integrations.deploys_store import DeployStore

REPO = "pantheon-team/pantheon-web"


def ts(minutes_ago: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


def commit(sha: str, login: str | None, msg: str = "change", name: str | None = None) -> dict:
    return {"sha": sha, "author": {"login": login} if login else None,
            "commit": {"message": msg, "author": {"name": name or login or "Someone", "date": ts(5)}}, "parents": [{}]}


class FakeGitHub:
    """Tiny in-memory GitHub. Every JSON response carries an ETag; matching If-None-Match -> 304."""

    def __init__(self) -> None:
        self.login = "TanayJain24"
        self.default_branch = "main"
        self.branches = {"main": [commit("m1", "TanayJain24", "init")], "staging": [commit("s1", "TanayJain24", "s")]}
        self.pulls: list[dict] = []
        self.pull_detail: dict[int, dict] = {}
        self.deployments: list[dict] = []
        self.statuses: dict[int, list[dict]] = {}
        self.status: dict[str, dict] = {}
        self.checks: dict[str, list[dict]] = {}
        self.remaining = 4999
        self.calls: list[str] = []
        self.auth_headers: list[str] = []

    def push(self, branch: str, *commits: dict) -> None:
        self.branches[branch] = list(commits) + self.branches[branch]

    def deploy(self, did: int, sha: str, env: str = "Production", state: str | None = None, minutes_ago: float = 1):
        self.deployments.insert(0, {"id": did, "sha": sha, "ref": sha, "environment": env, "creator": {"login": "vercel[bot]"},
                                    "created_at": ts(minutes_ago), "production_environment": False})
        self.statuses[did] = []
        if state:
            self.set_state(did, state)

    def set_state(self, did: int, state: str) -> None:
        self.statuses[did].insert(0, {"state": state, "created_at": ts(0), "environment_url": f"https://app-{did}.vercel.app",
                                      "target_url": f"https://vercel.com/team/app/{did}", "log_url": f"https://app-{did}.vercel.app",
                                      "description": "Deployment has failed" if state == "failure" else "ok"})

    def route(self, path: str, q: dict) -> object:
        p = path.removeprefix(f"/repos/{REPO}")
        if path == "/user":
            return {"login": self.login}
        if path == "/rate_limit":
            return {"resources": {"core": {"limit": 5000, "remaining": self.remaining, "reset": 2_000_000_000, "used": 1}}}
        if p == "":
            return {"default_branch": self.default_branch}
        if p == "/branches":
            return [{"name": b} for b in self.branches]
        if p == "/commits":
            return self.branches[q["sha"]][: int(q.get("per_page", 30))]
        if p.startswith("/commits/") and p.endswith("/status"):
            sha = p.split("/")[2]
            return self.status.get(sha, {"state": "pending", "statuses": []})
        if p.startswith("/commits/") and p.endswith("/check-runs"):
            return {"check_runs": self.checks.get(p.split("/")[2], [])}
        if p.startswith("/commits/"):
            sha = p.split("/")[2]
            for cs in self.branches.values():
                for c in cs:
                    if c["sha"] == sha:
                        return c
            return commit(sha, "ghost")
        if p == "/pulls":
            return self.pulls
        if p.startswith("/pulls/"):
            return self.pull_detail.get(int(p.split("/")[2]), {})
        if p == "/deployments":
            return self.deployments
        if p.startswith("/deployments/") and p.endswith("/statuses"):
            return self.statuses.get(int(p.split("/")[2]), [])
        return None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.auth_headers.append(request.headers.get("authorization", ""))
        q = dict(request.url.params)
        body = self.route(request.url.path, q)
        self.calls.append(request.url.path)
        if body is None:
            return httpx.Response(404, json={"message": "Not Found"})
        raw = json.dumps(body, sort_keys=True)
        etag = '"' + hashlib.sha1(raw.encode()).hexdigest() + '"'
        headers = {"etag": etag, "x-ratelimit-limit": "5000", "x-ratelimit-remaining": str(self.remaining),
                   "x-ratelimit-reset": "2000000000"}
        if request.headers.get("if-none-match") == etag:
            return httpx.Response(304, headers=headers)
        self.remaining -= 1
        return httpx.Response(200, content=raw.encode(), headers={**headers, "content-type": "application/json"})


@pytest.fixture()
def gh():
    return FakeGitHub()


def make(tmp_path: Path, gh: FakeGitHub, token: str | None = "tok-secret"):
    store = DeployStore(tmp_path / "deploys.sqlite")
    client = GitHubClient(store, token_fn=lambda: token, transport=httpx.MockTransport(gh.handler))
    sent: list[tuple] = []
    mon = DeployMonitor(store, client, sender=lambda title, msg, **kw: sent.append((title, msg, kw)))
    return store, client, mon, sent


T = Tracked(project_id="pantheon", name="Pantheon", repo=REPO, me_names={"Tanay Jain"})


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------------------------------- client
def test_parse_repo_variants():
    assert parse_repo("https://github.com/pantheon-team/pantheon-web.git") == REPO
    assert parse_repo("git@github.com:TanayJain24/evo-racing-sim.git") == "TanayJain24/evo-racing-sim"
    assert parse_repo("github.com/TanayJain24/racecar-simulator") == "TanayJain24/racecar-simulator"
    assert parse_repo("TanayJain24/TanayOS") == "TanayJain24/TanayOS"
    assert parse_repo("https://gitlab.com/x/y") is None
    assert parse_repo(None) is None


def test_conditional_requests_reuse_etag(tmp_path, gh):
    store, client, _, _ = make(tmp_path, gh)

    async def go():
        a = await client.get(f"/repos/{REPO}/deployments")
        b = await client.get(f"/repos/{REPO}/deployments")
        await client.aclose()
        return a, b

    a, b = run(go())
    assert a == b == []
    assert client.requests == 2 and client.not_modified == 1
    assert client.rate["remaining"] == 4998  # the 304 didn't cost anything
    assert gh.auth_headers[0] == "Bearer tok-secret"


def test_rate_limit_reserve_and_auth(tmp_path, gh):
    store, client, _, _ = make(tmp_path, gh)
    gh.remaining = 100

    async def go():
        await client.get("/user")
        with pytest.raises(RateLimited):
            await client.get("/user")

    run(go())
    _, noauth, _, _ = make(tmp_path / "b", gh, token=None)
    with pytest.raises(NotAuthed):
        run(noauth.get("/user"))


# ---------------------------------------------------------------------------------------------------- monitor
def test_first_poll_is_silent_then_push_by_other_notifies(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    gh.deploy(1, "m1", state="failure", minutes_ago=30)  # pre-existing failure: recorded, not notified
    run(mon.poll(T))
    assert sent == []
    assert store.head(REPO, "main") == "m1" and store.head(REPO, "staging") == "s1"
    assert store.deploy(REPO, 1)["state"] == "failure"

    gh.push("main", commit("m3", "alice", "Fix login"), commit("m2", "alice", "Add page"))
    run(mon.poll(T))
    assert len(sent) == 1
    title, msg, kw = sent[0]
    assert title == "TanayOS · Pantheon"
    assert msg.startswith("Pantheon: alice pushed 2 commits to main")
    assert "Fix login" in msg
    pushes = store.pushes([REPO])
    assert pushes[0]["by_others"] and pushes[0]["count"] == 2 and pushes[0]["before_sha"] == "m1"

    # own push: recorded, not notified (login match, and a name match for commits without a linked login)
    gh.push("staging", commit("s2", "TanayJain24"), commit("s3", None, name="Tanay Jain"))
    gh.branches["staging"] = [gh.branches["staging"][1], gh.branches["staging"][0]] + gh.branches["staging"][2:]
    run(mon.poll(T))
    assert len(sent) == 1
    assert store.pushes([REPO])[0]["by_others"] is False


def test_notifications_dedupe_across_restart(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    run(mon.poll(T))
    gh.push("main", commit("m2", "bob"))
    run(mon.poll(T))
    assert len(sent) == 1
    # "restart": new store/monitor on the same sqlite file; forget the head so the same push is re-detected
    store2 = DeployStore(tmp_path / "deploys.sqlite")
    store2.set_head(REPO, "main", "m1")
    client2 = GitHubClient(store2, token_fn=lambda: "t", transport=httpx.MockTransport(gh.handler))
    sent2: list = []
    mon2 = DeployMonitor(store2, client2, sender=lambda *a, **k: sent2.append(a))
    run(mon2.poll(T))
    assert sent2 == []


def test_deploy_failure_then_recovery(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    run(mon.poll(T))
    gh.push("main", commit("m2", "alice", "Break prod"))
    gh.deploy(10, "m2")  # building
    run(mon.poll(T))
    sent.clear()
    assert store.deploy(REPO, 10)["state"] == "pending"
    assert mon.inflight(REPO)
    gh.set_state(10, "failure")
    run(mon.poll(T))
    assert [m for _, m, _ in sent] == ["Pantheon production deploy FAILED — triggered by alice's push (m2)"]
    assert sent[0][2]["open_url"] == "https://app-10.vercel.app"
    alerts = deploys_alerts(tmp_path, store)
    assert alerts and alerts[0]["kind"] == "deploy_failed" and "alice" in alerts[0]["message"]

    sent.clear()
    gh.push("main", commit("m3", "TanayJain24", "Fix prod"))
    gh.deploy(11, "m3", state="success")
    run(mon.poll(T))
    assert [m for _, m, _ in sent] == ["Pantheon production deploy recovered — m3 by you is live"]
    assert deploys_alerts(tmp_path, store) == []
    # a superseded (inactive) status never overwrites the recorded success
    gh.set_state(11, "inactive")
    run(mon.poll(T))
    assert store.deploy(REPO, 11)["state"] == "success"


def deploys_alerts(tmp_path, store):
    rt = deploys.DeploysRuntime.__new__(deploys.DeploysRuntime)
    rt.store = store
    deploys.set_runtime(rt)
    try:
        store.kv_set("project_repos", {"pantheon": REPO})
        return deploys.project_alerts("pantheon")
    finally:
        deploys.set_runtime(None)


def test_all_deploys_toggle_and_preview_branch(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    run(mon.poll(T))
    gh.push("staging", commit("s2", "TanayJain24", "Preview me"))
    gh.deploy(20, "s2", env="Preview", state="success")
    run(mon.poll(T))
    assert sent == []  # all_deploys is off by default
    store.update_settings({"notify": {"all_deploys": True}})
    gh.push("staging", commit("s3", "carol", "More"))
    gh.deploy(21, "s3", env="Preview", state="success")
    store.update_settings({"notify": {"pushes_by_others": False}})
    run(mon.poll(T))
    assert [m for _, m, _ in sent] == ["Pantheon preview deploy ready to staging — s3 by carol"]
    assert store.deploy(REPO, 21)["branch"] == "staging"


def test_pr_merge_by_other_notifies_once(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    run(mon.poll(T))
    gh.pulls = [{"number": 42, "title": "Add drills", "user": {"login": "dave"}, "base": {"ref": "main"},
                 "merged_at": ts(1), "html_url": "https://github.com/x/pull/42", "merge_commit_sha": "mm"},
                {"number": 43, "title": "closed, not merged", "user": {"login": "dave"}, "base": {"ref": "main"},
                 "merged_at": None}]
    gh.pull_detail[42] = {"merged_by": {"login": "erin"}}
    gh.push("main", commit("mm", "erin", "Merge pull request #42"))
    run(mon.poll(T))
    assert [m for _, m, _ in sent] == ["Pantheon: erin merged PR #42 “Add drills” (by dave) into main"]
    assert store.pushes([REPO])[0]["merge_pr"] == 42


def test_checks_failure_on_head_notifies_but_vercel_status_does_not(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    run(mon.poll(T))
    gh.push("main", commit("m2", "alice"))
    gh.status["m2"] = {"state": "failure", "statuses": [{"context": "Vercel", "state": "failure"}]}
    run(mon.poll(T))
    sent.clear()  # (the push notification)
    assert store.head_check(REPO, "main")["state"] == "failure"
    assert sent == []
    gh.push("main", commit("m3", "alice"))
    gh.checks["m3"] = [{"name": "checks", "status": "completed", "conclusion": "failure", "app": {"slug": "github-actions"},
                        "html_url": "https://github.com/run/1"}]
    gh.status["m3"] = {"state": "success", "statuses": []}
    run(mon.poll(T))
    msgs = [m for _, m, _ in sent]
    assert "Pantheon: checks failed on main (m3 by alice): checks" in msgs


def test_global_notifications_off_suppresses(tmp_path, gh):
    store, client, mon, sent = make(tmp_path, gh)
    mon.enabled_fn = lambda: False
    run(mon.poll(T))
    gh.push("main", commit("m2", "alice"))
    run(mon.poll(T))
    assert sent == [] and store.was_notified(f"push:{REPO}:main:m2")


# ---------------------------------------------------------------------------------------------------- local git
def _g(cwd, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=cwd, check=True,
                   capture_output=True)


def test_local_git_awareness(tmp_path):
    remote = tmp_path / "remote.git"
    _g(tmp_path, "init", "-q", "--bare", str(remote))
    a = tmp_path / "a"
    _g(tmp_path, "clone", "-q", str(remote), str(a))
    (a / "f").write_text("1")
    _g(a, "add", ".")
    _g(a, "commit", "-q", "-m", "one")
    _g(a, "push", "-q", "origin", "HEAD:refs/heads/staging")
    _g(a, "branch", "-q", "-m", "staging")
    _g(a, "branch", "-q", "--set-upstream-to=origin/staging")
    # someone else pushes to staging
    b = tmp_path / "b"
    _g(tmp_path, "clone", "-q", "-b", "staging", str(remote), str(b))
    (b / "g").write_text("2")
    _g(b, "add", ".")
    _g(b, "commit", "-q", "-m", "theirs")
    _g(b, "push", "-q", "origin", "staging")
    # we have an unpushed commit + a dirty file
    (a / "h").write_text("3")
    _g(a, "add", ".")
    _g(a, "commit", "-q", "-m", "mine, unpushed")
    (a / "dirty").write_text("x")

    snap = deploys_git.compute(str(a))
    assert snap["is_repo"] and snap["branch"] == "staging" and snap["upstream"] == "origin/staging"
    assert snap["ahead"] == 1 and snap["behind"] == 0  # not fetched yet
    assert [c["subject"] for c in snap["unpushed"]] == ["mine, unpushed"]
    assert snap["changed_files"] == 1 and snap["untracked"] == 1
    ok, err = deploys_git.fetch(str(a))
    assert ok, err
    snap = deploys_git.compute(str(a))
    assert snap["behind"] == 1
    assert "1 unpushed commit · behind origin/staging by 1 on staging" in snap["summary"]
    assert deploys_git.compute(str(tmp_path / "nope"))["is_repo"] is False


# ---------------------------------------------------------------------------------------------------- REST / chat
@pytest.fixture()
def rt_client(env, tmp_path, gh):
    from fastapi.testclient import TestClient

    from tanayos_orchestrator.app import app

    rt = deploys.DeploysRuntime(env["data"], sender=None)
    rt.client = GitHubClient(rt.store, token_fn=lambda: "tok-SECRET-123", transport=httpx.MockTransport(gh.handler))
    rt.monitor.client = rt.client
    rt._me_names = {"Tanay Jain"}
    rt.store.update_settings({"repos": {"demo": REPO}})
    deploys.set_runtime(rt)
    with TestClient(app) as c:
        yield c, rt
    deploys.set_runtime(None)


def test_rest_endpoints(rt_client, gh):
    c, rt = rt_client
    r = c.get("/api/integrations/deploys/git")
    assert r.status_code == 200
    projects = r.json()["projects"]
    assert projects["demo"]["is_repo"] and projects["demo"]["changed_files"] == 1
    assert "ghost" not in projects

    gh.deploy(5, "m1", state="failure", minutes_ago=10)
    r = c.post("/api/integrations/deploys/refresh", json={})
    assert r.json()["ok"] is True, r.json()
    assert c.post("/api/integrations/deploys/refresh", json={}).json()["throttled"] is True

    d = c.get("/api/integrations/deploys/projects/demo").json()
    assert d["repo"] == REPO and d["repo_source"] == "settings"
    assert d["deploys"][0]["env"] == "production" and d["deploys"][0]["state"] == "failure"
    assert d["alerts"][0]["kind"] == "deploy_failed"
    assert set(d["watched_branches"]) == {"main", "staging"}
    assert d["git"]["branch"]
    assert c.get("/api/integrations/deploys/projects/nope").status_code == 404

    assert c.get("/api/integrations/deploys/alerts").json()["demo"][0]["kind"] == "deploy_failed"
    assert c.get("/api/integrations/deploys/deploys?project_id=demo").json()[0]["id"] == 5
    assert c.get("/api/integrations/deploys/pushes?others=1").json() == []

    s = c.put("/api/integrations/deploys/settings", json={"notify": {"all_deploys": True}}).json()
    assert s["notify"]["all_deploys"] is True and s["notify"]["pushes_by_others"] is True
    assert c.put("/api/integrations/deploys/settings", json={"notify": {"bogus": True}}).status_code == 400
    assert c.put("/api/integrations/deploys/settings", json={"repos": {"demo": "not a repo"}}).status_code == 400

    st = c.get("/api/integrations/deploys/status").json()
    assert st["gh"]["authed"] is True and st["rate"]["remaining"] > 0
    demo = next(x for x in st["repos"] if x["project_id"] == "demo")
    assert demo["repo"] == REPO and demo["alerts"] == 1
    assert "tok-SECRET-123" not in json.dumps(st)


def test_vercel_token_roundtrip(rt_client, monkeypatch, tmp_path):
    c, rt = rt_client
    monkeypatch.setenv("TANAYOS_SECRETS_FILE", "1")
    assert c.put("/api/integrations/deploys/vercel-token", json={"token": "x"}).status_code == 400
    assert c.put("/api/integrations/deploys/vercel-token", json={"token": "vercel_abcdefgh123"}).json()["vercel_token"]
    assert c.get("/api/integrations/deploys/status").json()["vercel_token"] is True
    assert c.delete("/api/integrations/deploys/vercel-token").json()["vercel_token"] is False


def _req(msg):
    from tanayos_core.models import ChatRequest, RouterDecision

    return ChatRequest(message=msg, conversation_id="c1"), RouterDecision(intent="general_question")


def test_chat_claims_deploy_and_push_questions(rt_client, gh):
    c, rt = rt_client
    orch = c.app.state.orch
    run(rt.poll_github(orch))
    gh.push("main", commit("m2", "alice", "Hotfix"))
    gh.deploy(7, "m2", state="success")
    run(rt.poll_github(orch))

    for q in ("did anyone push to main?", "has anybody pushed to staging today?", "who pushed to main?"):
        req, dec = _req(q)
        reply = run(deploys.handle_chat(orch, req, dec))
        assert reply is not None, q
        assert reply.content.startswith("Yes —") and "alice pushed 1 commit to main" in reply.content
    for q in ("is pantheon prod deployed?", "what's the deploy status", "did the deploy fail?"):
        req, dec = _req(q)
        reply = run(deploys.handle_chat(orch, req, dec))
        assert reply is not None, q
        assert "Production: ✓ success · m2 by alice" in reply.content
    for q in ("deploy pantheon to production", "can you push my changes", "push it", "what's on my calendar?",
              "did you push the fix?"):
        req, dec = _req(q)
        assert run(deploys.handle_chat(orch, req, dec)) is None, q


def test_briefing_and_doctor(rt_client, gh):
    c, rt = rt_client
    orch = c.app.state.orch
    run(rt.refresh_git(orch, allow_fetch=False))
    run(rt.poll_github(orch))
    gh.push("main", commit("m2", "alice", "Hotfix"))
    gh.deploy(8, "m2", state="error")
    run(rt.poll_github(orch))
    sec = run(deploys.briefing(orch))
    assert sec["title"] == "Code"
    text = "\n".join(sec["lines"])
    assert "Production deploy failed — m2 by alice" in text
    assert "Demo: 1 uncommitted change" in text
    assert "deploys since yesterday: production 0 ✓ 1 ✗" in text
    assert "alice pushed 1 commit to main" in text
    assert sec["items"][0]["kind"] == "deploy_failed"

    checks = run(deploys.doctor(orch))
    names = {x["name"]: x for x in checks}
    assert names["gh logged in"]["ok"] and "TanayJain24" in names["gh logged in"]["detail"]
    assert names["GitHub rate limit"]["ok"]
    assert names[f"Deploy tracking: {REPO}"]["ok"]
