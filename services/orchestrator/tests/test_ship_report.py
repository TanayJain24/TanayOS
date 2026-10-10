"""Ship reports, links, pre-existing changes, report checklist and chat summaries (tmp repos + fake claude only)."""
import json
from pathlib import Path

from tanayos_core.models import ProjectConfig, ReportItem, ShipReport, ShipState
from tanayos_orchestrator.report import (
    NO_REPORT_NOTE,
    build_links,
    parse_porcelain,
    parse_ship_report,
    pushed_message,
    ready_message,
)
from test_ship import git, make_client, ship, ship_env, wait_for  # noqa: F401  (ship_env is a fixture)

REPORT = {
    "summary": "Fixed the countdown; AI spawn needs a TORCS change.",
    "fixed": [{"title": "Countdown never starts", "detail": "timer reset", "files": ["visualization/server.py"],
               "how_to_verify": "Open Race the AI, click Start: 3-2-1 shows"}],
    "not_fixed": [{"title": "AI car spawns off track", "detail": "x", "blocker": "needs TORCS track file access"}],
    "notes": ["ran pytest"],
}


# ------------------------------------------------------------------ units
def test_parse_valid_report():
    text = "All done.\n\n```ship-report\n" + json.dumps(REPORT) + "\n```\n"
    r = parse_ship_report(text)
    assert r.summary.startswith("Fixed the countdown")
    assert r.fixed[0].title == "Countdown never starts" and r.fixed[0].files == ["visualization/server.py"]
    assert r.fixed[0].how_to_verify.startswith("Open Race the AI")
    assert r.not_fixed[0].blocker == "needs TORCS track file access"
    assert r.notes == ["ran pytest"] and r.commits == []


def test_parse_tolerant_shapes():
    body = {"fixed": ["plain string bug", {"bug": "alt key", "files": "a.py, b.py", "verify": "click"}, 42],
            "not_fixed": [{"title": "t", "reason": "no access"}], "notes": "single note"}
    r = parse_ship_report("x\n```json ship-report\n" + json.dumps(body))  # unterminated + json tag
    assert [i.title for i in r.fixed] == ["plain string bug", "alt key"]
    assert r.fixed[1].files == ["a.py", "b.py"] and r.fixed[1].how_to_verify == "click"
    assert r.not_fixed[0].blocker == "no access" and r.notes == ["single note"]
    assert r.summary == "x"  # no summary key -> text outside the block
    # trailing prose inside the fence around the JSON
    r = parse_ship_report("```ship-report\nHere it is: " + json.dumps(REPORT) + " thanks\n```")
    assert len(r.fixed) == 1


def test_how_to_verify_is_capped_at_a_word_boundary():
    from tanayos_orchestrator.report import cap_line

    long = "Open the calendar page, " + "then click every single past assignment one after another " * 5
    r = parse_ship_report("```ship-report\n" + json.dumps({"fixed": [{"title": "t", "detail": long,
                                                                        "how_to_verify": long}]}) + "\n```")
    hv = r.fixed[0].how_to_verify
    assert len(hv) <= 140 and hv.endswith("…") and hv.startswith("Open the calendar page")
    assert not hv[:-1].endswith(" ") and long.startswith(hv[:-1].rstrip(","))
    assert r.fixed[0].detail == long.strip()  # detail is kept as is
    assert cap_line("Calendar → click a past assignment") == "Calendar → click a past assignment"
    assert cap_line("a\nb") == "a b"


def test_parse_invalid_and_missing():
    r = parse_ship_report("I fixed stuff.\n```ship-report\n{not json at all\n```")
    assert r.notes == [NO_REPORT_NOTE] and r.summary == "I fixed stuff." and not r.fixed
    long = "word " * 200
    r = parse_ship_report(long)
    assert r.notes == [NO_REPORT_NOTE] and len(r.summary) <= 400
    assert parse_ship_report(None).notes == [NO_REPORT_NOTE]


def test_porcelain_and_links():
    out = " M src/a.ts\n?? notes/wip.md\nR  old.py -> new.py\n?? \"sp ace.txt\"\n"
    assert parse_porcelain(out) == ["src/a.ts", "notes/wip.md", "new.py", "sp ace.txt"]
    cfg = ProjectConfig(id="p", name="P", path="/x", staging_url="http://localhost:3000/")
    assert build_links(cfg, "http://localhost:3000") == [{"label": "Local", "url": "http://localhost:3000"}]
    cfg = ProjectConfig(id="p", name="P", path="/x", staging_url="https://staging.example.com")
    assert [x["label"] for x in build_links(cfg, "http://localhost:3000")] == ["Local", "Staging"]
    assert build_links(cfg, None) == [{"label": "Staging", "url": "https://staging.example.com"}]


def test_chat_messages_are_concise():
    cfg = ProjectConfig(id="racing-ai", name="Racing AI", path="/x", staging_url="http://localhost:8000",
                        ship={"push_command": "git push origin HEAD"})
    st = ShipState(project_id="racing-ai", commits_ahead=1, links=[{"label": "Local", "url": "http://localhost:8000"}],
                   report=ShipReport(fixed=[ReportItem(title="Countdown", how_to_verify="click Start")],
                                     not_fixed=[ReportItem(title="Spawn", blocker="needs TORCS")]))
    m = ready_message(cfg, st)
    assert "**Racing AI**" in m and "1 fixed, 1 not fixed" in m and "Spawn — needs TORCS" in m
    assert "http://localhost:8000" in m and "Review then click **Push**" in m
    m = ready_message(cfg, st, failed_checks=["pytest"])
    assert "Checks failed (`pytest`)" in m and "Push**" not in m
    m = pushed_message(cfg, st, "main")
    assert m.splitlines()[0] == "Pushed **Racing AI** to `main`. Verify on http://localhost:8000:"
    assert "- [ ] Countdown — click Start" in m and "Not fixed:" in m and "- Spawn — needs TORCS" in m
    assert len(m) < 600


# ------------------------------------------------------------------ integration (tmp repo + fake claude)
def _set_cfg(ship_env, **top):
    p = ship_env["projects"] / "shipdemo.yaml"
    cfg = json.loads(p.read_text())
    cfg.update(top)
    p.write_text(json.dumps(cfg))


def _assistant_msgs(c, conv="chat-general"):
    """Summaries go to the chat that started the run; a run with no chat origin reports to the project's chat."""
    return [m for m in c.get("/api/chat/history", params={"conversation_id": conv}).json()
            if m["role"] == "assistant"]


def test_report_links_checklist_and_chat(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", "1")
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps(REPORT))
    _set_cfg(ship_env, staging_url="https://staging.example.com")
    work = ship_env["work"]
    (work / "wip.txt").write_text("user's work in progress\n")  # pre-existing, untracked
    head_before = git(work, "rev-parse", "--short", "HEAD")
    c, opened = make_client(ship_env)
    try:
        r = c.post("/api/chat", json={"message": "/start shipdemo the race is broken, fix it"})
        agent_id = r.json()["agent_id"]
        assert agent_id
        st = wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "failed", "checks_failed") and s)
        assert st["stage"] == "ready_to_push", st

        # pre-existing changes: recorded, shown as an ok step, told to the agent
        assert st["preexisting_changes"] == ["wip.txt"]
        ws = next(s for s in st["steps"] if s["name"] == "workspace")
        assert ws["status"] == "ok" and "wip.txt" in ws["detail"]
        prompt = json.loads(ship_env["argv"].read_text())["argv"][-1]
        assert "already had uncommitted changes by the user before you started: [`wip.txt`]" in prompt
        assert "Do not revert them" in prompt
        assert "TodoWrite" in prompt and "subagents" in prompt and "ship-report" in prompt
        assert "how_to_verify: ONE imperative line" in prompt and "title: ≤ 8 words" in prompt

        # report parsed + commits from git; summary shown without the block
        rep = st["report"]
        assert rep["fixed"][0]["title"] == "Countdown never starts" and rep["fixed"][0]["checked"] is False
        assert rep["not_fixed"][0]["blocker"] == "needs TORCS track file access"
        assert len(rep["commits"]) == 1 and rep["commits"][0].endswith(" fake agent commit")
        assert not rep["commits"][0].startswith(head_before)
        agent = c.get(f"/api/agents/{agent_id}").json()
        assert agent["summary"] == "Created hello.txt." and "ship-report" not in agent["summary"]
        assert agent["progress"]["total"] == 3 and agent["progress"]["done"] == 2
        assert [s["status"] for s in agent["progress"]["subagents"]] == ["completed", "failed"]

        url = f"http://localhost:{ship_env['port']}"
        assert st["links"] == [{"label": "Local", "url": url},
                               {"label": "Staging", "url": "https://staging.example.com"}]

        # the completion summary is posted asynchronously right after the stage changes
        msgs = wait_for(lambda: (m := _assistant_msgs(c)) and "1 fixed, 1 not fixed" in m[-1]["content"] and m)
        ready = msgs[-1]["content"]
        assert "**ShipDemo**" in ready and "1 fixed, 1 not fixed" in ready and "Review then click **Push**" in ready
        assert "needs TORCS track file access" in ready

        # checklist
        r = c.post("/api/projects/shipdemo/ship/report/check", json={"section": "fixed", "index": 0, "checked": True})
        assert r.status_code == 200 and r.json()["report"]["fixed"][0]["checked"] is True
        saved = json.loads((ship_env["data"] / "ship" / "shipdemo.json").read_text())
        assert saved["state"]["report"]["fixed"][0]["checked"] is True
        assert c.post("/api/projects/shipdemo/ship/report/check",
                      json={"section": "not_fixed", "index": 5, "checked": True}).status_code == 404
        assert c.post("/api/projects/shipdemo/ship/report/check",
                      json={"section": "bogus", "index": 0, "checked": True}).status_code == 422
        orch = c.app.state.orch
        assert orch.db.list_events(limit=5, project_id="shipdemo")[0].type == "ship.updated"

        # push -> links kept, verify checklist posted to chat
        st = c.post("/api/projects/shipdemo/ship/push", json={"confirm": True}).json()
        assert st["stage"] == "pushed" and len(st["links"]) == 2
        pushed = _assistant_msgs(c)[-1]["content"]
        assert pushed.startswith("Pushed **ShipDemo** to `staging`. Verify on https://staging.example.com:")
        assert "- [ ] Countdown never starts — Open Race the AI, click Start: 3-2-1 shows" in pushed
        assert "Not fixed:" in pushed and "AI car spawns off track — needs TORCS track file access" in pushed
    finally:
        c.__exit__(None, None, None)


def test_missing_report_and_failed_checks_message(ship_env, monkeypatch):
    ship_env["write_cfg"](checks=["echo nope; false"], open_local=False)
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", "{not valid json")
    c, _ = make_client(ship_env)
    try:
        assert c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "fix"}).status_code == 200
        st = wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "checks_failed", "failed") and s)
        assert st["stage"] == "checks_failed"
        ws = next(s for s in st["steps"] if s["name"] == "workspace")
        assert ws["status"] == "ok" and ws["detail"].startswith("clean")
        assert st["preexisting_changes"] == []
        prompt = json.loads(ship_env["argv"].read_text())["argv"][-1]
        assert "already had uncommitted changes" not in prompt
        rep = st["report"]
        assert rep["notes"] == [NO_REPORT_NOTE] and rep["summary"].startswith("Created hello.txt.")
        assert st["links"] == []
        msg = wait_for(lambda: (m := _assistant_msgs(c, "chat-shipdemo")) and "Checks failed" in m[-1]["content"] and m)[-1]["content"]
        assert "no structured report" in msg and "Checks failed (`echo nope; false`)" in msg
        assert c.post("/api/projects/shipdemo/ship/report/check",
                      json={"section": "fixed", "index": 0, "checked": True}).status_code == 404
    finally:
        c.__exit__(None, None, None)


def test_check_without_report_is_409(ship_env):
    c, _ = make_client(ship_env)
    try:
        r = c.post("/api/projects/shipdemo/ship/report/check", json={"section": "fixed", "index": 0, "checked": True})
        assert r.status_code == 409 and "no ship report" in r.json()["detail"]
        assert c.post("/api/projects/nope/ship/report/check",
                      json={"section": "fixed", "index": 0}).status_code == 404
    finally:
        c.__exit__(None, None, None)


def test_raw_result_fallback_reads_agent_log(tmp_path):
    """If the agent.completed event was missed (heal path), the report comes from the raw stream log."""
    from tanayos_orchestrator.ship import ShipService

    class O:  # minimal orchestrator stand-in
        class settings:
            data_dir = tmp_path

    svc = ShipService.__new__(ShipService)
    svc.orch, svc._results = O(), {}
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "agent-x.raw.jsonl").write_text(
        '{"type": "assistant"}\nnot json\n' + json.dumps({"type": "result", "result": "R```ship-report\n{}\n```"}) + "\n")
    assert svc._raw_result("agent-x").startswith("R```ship-report")
    assert svc._raw_result("agent-missing") is None
    assert Path(tmp_path / "agents").is_dir()
