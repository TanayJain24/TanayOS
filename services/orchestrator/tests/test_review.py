"""Verify-on-staging review (Chrome side panel): verdicts + notes, review summary, needs_work attention,
GET /api/review/match, and POST .../ship/send-back. Tmp repos + the fake claude binary only."""
import json

from tanayos_core.models import ProjectConfig, ReportItem, ShipReport, ShipState
from tanayos_orchestrator.app_helpers import normalize_origin
from tanayos_orchestrator.attention import PRIORITY, ship_attention
from tanayos_orchestrator.report import pushed_message, send_back_prompt
from test_ship import make_client, ship, ship_env, wait_for  # noqa: F401  (ship_env is a fixture)

REPORT = {
    "summary": "Fixed two things.",
    "fixed": [
        {"title": "Countdown never starts", "detail": "timer reset", "files": ["visualization/server.py"],
         "how_to_verify": "Click Start: 3-2-1 shows"},
        {"title": "Leaderboard empty", "detail": "query fixed", "files": ["api/board.py"],
         "how_to_verify": "Open /board"},
    ],
    "not_fixed": [{"title": "AI car spawns off track", "blocker": "needs TORCS"}],
    "notes": [],
    "questions": [],
}
REPORT2 = {"summary": "Second pass.", "fixed": [{"title": "Countdown really fixed", "how_to_verify": "Click Start"}],
           "not_fixed": [], "notes": [], "questions": []}


# ------------------------------------------------------------------ units
def test_report_item_verdict_mirrors_checked():
    assert ReportItem(title="a").verdict == "unchecked" and ReportItem(title="a").checked is False
    legacy = ReportItem.model_validate({"title": "a", "checked": True})  # state saved before verdicts existed
    assert legacy.verdict == "fixed" and legacy.checked is True
    i = ReportItem(title="a", verdict="needs_work", checked=True)
    assert i.checked is False
    i.set_verdict("fixed", "works now")
    assert i.checked is True and i.note == "works now"
    i.set_verdict("needs_work")
    assert i.checked is False and i.note == "works now"  # note kept when not given


def test_review_summary_and_attention():
    st = ShipState(project_id="p", report=ShipReport(fixed=[
        ReportItem(title="a", verdict="fixed"), ReportItem(title="b", verdict="needs_work"),
        ReportItem(title="c", verdict="needs_work"), ReportItem(title="d")]))
    r = st.recompute_review()
    assert (r.total, r.fixed, r.needs_work, r.unchecked) == (4, 1, 2, 1)
    assert PRIORITY.index("needs_work") == PRIORITY.index("needs_answer") + 1
    st.questions = ["Which one?"]
    assert [a.kind for a in ship_attention(st, "P")] == ["needs_answer", "needs_work"]
    assert ship_attention(st, "P")[1].message == "2 items need work"
    st.sent_back = True
    assert "needs_work" not in [a.kind for a in ship_attention(st, "P")]
    assert ShipState(project_id="p").recompute_review().total == 0


def test_normalize_origin():
    assert normalize_origin("http://127.0.0.1:3000/drills?x=1#h") == ("http", "localhost", 3000)
    assert normalize_origin("http://localhost:3000") == normalize_origin("http://127.0.0.1:3000/")
    assert normalize_origin("https://Staging.Example.com/a/b") == ("https", "staging.example.com", 443)
    assert normalize_origin("https://staging.example.com:443") == normalize_origin("https://staging.example.com")
    assert normalize_origin("staging.example.com") == ("https", "staging.example.com", 443)
    assert normalize_origin("http://localhost:3000") != normalize_origin("http://localhost:3001")
    assert normalize_origin("chrome://extensions") is None and normalize_origin("") is None


def test_send_back_prompt_and_pushed_hint():
    cfg = ProjectConfig(id="pantheon", name="Pantheon", path="/x")
    items = [ReportItem(title="Countdown", detail="timer reset", files=["a.py", "b.py"], how_to_verify="click Start",
                        verdict="needs_work", note="still stuck at 3"),
             ReportItem(title="Board", verdict="needs_work")]
    p = send_back_prompt(cfg, items, "both on Safari too")
    assert p.startswith("The user verified your previous fixes on the running site. These still need work:")
    assert "1. Countdown" in p and "What you said you did: timer reset (files: a.py, b.py)" in p
    assert "How to verify: click Start" in p and "User's note: still stuck at 3" in p and "2. Board" in p
    assert "Overall note from the user: both on Safari too" in p
    assert "Fix them properly" in p and "do NOT push" in p and "every item above, kept short" in p
    assert "how_to_verify one line ≤ 15 words" in p
    st = ShipState(project_id="pantheon", links=[{"label": "Staging", "url": "https://s.example.com"}],
                   report=ShipReport(fixed=[ReportItem(title="Countdown")]))
    assert "TanayOS side panel" in pushed_message(cfg, st, "staging")


# ------------------------------------------------------------------ integration
def _set_cfg(ship_env, **top):
    p = ship_env["projects"] / "shipdemo.yaml"
    cfg = json.loads(p.read_text())
    cfg.update(top)
    p.write_text(json.dumps(cfg))


def _verdict(c, section, index, verdict, note=None):
    body = {"section": section, "index": index, "verdict": verdict}
    if note is not None:
        body["note"] = note
    return c.post("/api/projects/shipdemo/ship/report/verdict", json=body)


def _argv_prompt(ship_env):
    try:
        return json.loads(ship_env["argv"].read_text())["argv"][-1]
    except (OSError, ValueError, IndexError, KeyError):
        return None


def _kinds(c):
    return [a["kind"] for a in c.get("/api/projects/shipdemo/attention").json()]


def _first_run(c, conv="chat-general"):
    r = c.post("/api/chat", json={"message": "/start shipdemo fix the race", "conversation_id": conv})
    assert r.json()["agent_id"], r.json()
    return wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "failed", "checks_failed") and s)


def test_verdicts_review_match_and_send_back(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps(REPORT))
    _set_cfg(ship_env, staging_url="https://staging.example.com",
             review_origins=["https://shipdemo-git-staging.vercel.app"])
    c, _ = make_client(ship_env)
    try:
        assert c.post("/api/projects/shipdemo/ship/send-back", json={}).status_code == 409  # no report yet
        assert _verdict(c, "fixed", 0, "fixed").status_code == 409
        st = _first_run(c)
        assert st["stage"] == "ready_to_push", st
        assert st["review"] == {"total": 2, "fixed": 0, "needs_work": 0, "unchecked": 2}
        assert st["report"]["fixed"][0]["verdict"] == "unchecked" and st["report"]["fixed"][0]["note"] == ""
        assert c.post("/api/projects/shipdemo/ship/send-back").status_code == 409  # nothing needs work

        # ---- review/match: origin only, localhost == 127.0.0.1, staging_url, review_origins
        port = ship_env["port"]
        m = c.get("/api/review/match", params={"url": f"http://127.0.0.1:{port}/race?x=1#top"})
        assert m.status_code == 200 and m.json()["project_id"] == "shipdemo"
        assert m.json()["project_name"] == "ShipDemo" and m.json()["ship"]["report"]["summary"] == "Fixed two things."
        assert c.get("/api/review/match", params={"url": "https://staging.example.com/drills"}).json()[
            "project_id"] == "shipdemo"
        assert c.get("/api/review/match", params={"url": "https://shipdemo-git-staging.vercel.app/"}).json()[
            "project_id"] == "shipdemo"
        r = c.get("/api/review/match", params={"url": "https://nope.example.com/"})
        assert r.status_code == 404 and "detail" in r.json()
        assert c.get("/api/review/match", params={"url": "chrome://newtab"}).status_code == 404
        assert c.get("/api/review/match").status_code == 422
        # preferred: origin only (the extension never sends paths / queries)
        assert c.get("/api/review/match", params={"origin": f"http://localhost:{port}"}).json()["project_id"] == "shipdemo"
        assert c.get("/api/review/match", params={"origin": "https://staging.example.com"}).json()[
            "project_id"] == "shipdemo"
        r = c.get("/api/review/match", params={"url": "https://nope.example.com/secret?state=abc"})
        assert r.status_code == 404 and "state=abc" not in r.text and "secret" not in r.text

        # ---- review/origins: normalized list the extension matches against locally
        o = c.get("/api/review/origins")
        assert o.status_code == 200
        origins = {(x["origin"], x["project_id"]) for x in o.json()["origins"]}
        assert ("https://staging.example.com", "shipdemo") in origins
        assert ("https://shipdemo-git-staging.vercel.app", "shipdemo") in origins
        assert (f"http://localhost:{port}", "shipdemo") in origins  # 127.0.0.1 local_url -> localhost
        assert all("?" not in x["origin"] and x["origin"].count("/") == 2 for x in o.json()["origins"])

        # ---- verdicts
        r = _verdict(c, "fixed", 0, "fixed", "works")
        assert r.status_code == 200
        it = r.json()["report"]["fixed"][0]
        assert (it["verdict"], it["checked"], it["note"]) == ("fixed", True, "works")
        r = _verdict(c, "fixed", 0, "needs_work", "still stuck at 3")
        it = r.json()["report"]["fixed"][0]
        assert (it["verdict"], it["checked"]) == ("needs_work", False)
        assert r.json()["review"] == {"total": 2, "fixed": 0, "needs_work": 1, "unchecked": 1}
        assert _verdict(c, "fixed", 1, "needs_work").json()["review"]["needs_work"] == 2
        assert _verdict(c, "fixed", 9, "fixed").status_code == 404
        assert _verdict(c, "bogus", 0, "fixed").status_code == 422
        assert _verdict(c, "fixed", 0, "maybe").status_code == 422
        assert c.post("/api/projects/nope/ship/report/verdict",
                      json={"section": "fixed", "index": 0, "verdict": "fixed"}).status_code == 404
        saved = json.loads((ship_env["data"] / "ship" / "shipdemo.json").read_text())["state"]
        assert saved["report"]["fixed"][0]["verdict"] == "needs_work" and saved["review"]["needs_work"] == 2
        assert saved["report"]["fixed"][0]["note"] == "still stuck at 3"
        att = c.get("/api/projects/shipdemo/attention").json()
        nw = next(a for a in att if a["kind"] == "needs_work")
        assert nw["message"] == "2 items need work" and nw["conversation_id"] == "chat-general"

        # old check endpoint sets verdict fixed/unchecked
        r = c.post("/api/projects/shipdemo/ship/report/check", json={"section": "fixed", "index": 1, "checked": True})
        assert r.json()["report"]["fixed"][1]["verdict"] == "fixed" and r.json()["review"]["needs_work"] == 1
        r = c.post("/api/projects/shipdemo/ship/report/check", json={"section": "fixed", "index": 1, "checked": False})
        assert r.json()["report"]["fixed"][1]["verdict"] == "unchecked"
        _verdict(c, "fixed", 1, "needs_work")
        _verdict(c, "not_fixed", 0, "needs_work", "try the other track file")

        # ---- send back (long-running follow-up so we can look at the in-between state)
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "sleep")
        first_agent = st["agent_id"]
        r = c.post("/api/projects/shipdemo/ship/send-back", json={"note": "check on mobile too"})
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["status"] == "started" and res["items"] == 3 and res["agent_id"] != first_agent
        assert "position" not in res
        prompt = wait_for(lambda: (p := _argv_prompt(ship_env)) and "These still need work" in p and p)
        assert "The user verified your previous fixes on the running site. These still need work:" in prompt
        assert "1. Countdown never starts" in prompt and "timer reset (files: visualization/server.py)" in prompt
        assert "User's note: still stuck at 3" in prompt and "How to verify: Click Start: 3-2-1 shows" in prompt
        assert "2. Leaderboard empty" in prompt and "3. AI car spawns off track" in prompt
        assert "Blocker you reported: needs TORCS" in prompt and "try the other track file" in prompt
        assert "Overall note from the user: check on mobile too" in prompt and "ship-report" in prompt
        st = ship(c)
        assert st["stage"] == "agent_running" and st["agent_id"] == res["agent_id"] and st["sent_back"] is True
        # reviewed report stays (still needs_work) until the new report arrives; attention cleared
        assert st["report"]["fixed"][0]["verdict"] == "needs_work" and st["review"]["needs_work"] == 2
        assert "needs_work" not in _kinds(c)
        hist = c.get("/api/chat/history", params={"conversation_id": "chat-general"}).json()
        sent = hist[-1]["content"]
        assert sent.startswith("Sent 3 items back to Claude on **ShipDemo**: Countdown never starts; Leaderboard empty")
        assert "check on mobile too" in sent and hist[-1]["provider"] == "system"
        orch = c.app.state.orch
        assert orch.db.origin_conversation(res["agent_id"]) == "chat-general"
        task = c.get(f"/api/tasks/{st['task_id']}").json()
        assert task["title"] == "Fix 3 items sent back from review"

        # busy -> a second send-back queues; a third is refused while one waits
        r2 = c.post("/api/projects/shipdemo/ship/send-back")
        assert r2.status_code == 200 and r2.json() == {"status": "queued", "position": 1, "items": 3}
        assert c.post("/api/projects/shipdemo/ship/send-back").status_code == 409

        # stop the first follow-up: the queued send-back starts and its report replaces the reviewed one
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
        monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps(REPORT2))
        assert c.post(f"/api/agents/{res['agent_id']}/stop").status_code == 200
        st = wait_for(lambda: (s := ship(c))["stage"] == "ready_to_push" and not s["queue"] and s, timeout=60)
        assert st["report"]["summary"] == "Second pass." and st["sent_back"] is False
        assert st["review"] == {"total": 1, "fixed": 0, "needs_work": 0, "unchecked": 1}
        assert "needs_work" not in _kinds(c)
        ready = c.get("/api/chat/history", params={"conversation_id": "chat-general"}).json()[-1]["content"]
        assert "Second pass" in ready or "1 fixed" in ready  # the follow-up's summary lands in the same chat
    finally:
        c.__exit__(None, None, None)


def test_needs_work_glows_again_after_failed_followup_and_new_mark(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps(REPORT))
    ship_env["write_cfg"](checks=["true"], open_local=False)
    c, _ = make_client(ship_env)
    try:
        st = _first_run(c)
        assert st["stage"] == "ready_to_push", st
        _verdict(c, "fixed", 0, "needs_work", "nope")
        assert "needs_work" in _kinds(c)
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "fail")
        assert c.post("/api/projects/shipdemo/ship/send-back").json()["status"] == "started"
        st = wait_for(lambda: (s := ship(c))["stage"] == "failed" and s)
        # the follow-up failed: the reviewed report is still there, still needs work, can be sent back again
        assert st["report"]["fixed"][0]["verdict"] == "needs_work" and st["sent_back"] is True
        kinds = _kinds(c)
        assert "agent_failed" in kinds and "needs_work" not in kinds
        _verdict(c, "fixed", 1, "needs_work")  # marking something new glows again
        assert ship(c)["sent_back"] is False and "needs_work" in _kinds(c)
        _verdict(c, "fixed", 0, "fixed")
        _verdict(c, "fixed", 1, "unchecked")
        assert "needs_work" not in _kinds(c)  # nothing needs work any more
    finally:
        c.__exit__(None, None, None)


def test_review_match_prefers_project_with_report(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps(REPORT))
    ship_env["write_cfg"](checks=["true"], open_local=False)
    _set_cfg(ship_env, staging_url="https://shared.example.com")
    (ship_env["projects"] / "other.yaml").write_text(json.dumps(
        {"id": "aaa-other", "name": "Other", "path": str(ship_env["repo"]),
         "review_origins": ["https://shared.example.com"]}))
    c, _ = make_client(ship_env)
    try:
        st = _first_run(c)
        assert st["report"] is not None
        m = c.get("/api/review/match", params={"url": "https://shared.example.com/x"}).json()
        assert m["project_id"] == "shipdemo"
        assert c.get("/api/review/match", params={"url": "https://shared.example.com"}).status_code == 200
    finally:
        c.__exit__(None, None, None)
