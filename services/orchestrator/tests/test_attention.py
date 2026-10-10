"""Project attention: ship stages, task-done notice, open questions (report + heuristic), unclicked suggested
commands, dismissals, and the live `project.updated` push. Tmp repos + the fake claude binary only."""
import json
from datetime import timedelta

from tanayos_core.models import ChatMessage, ProjectConfig, RouterDecision, ShipReport, ShipState, ShipStep, now
from tanayos_orchestrator.attention import ship_attention
from tanayos_orchestrator.report import parse_ship_report, ready_message, trailing_questions
from test_ship import make_client, ship, ship_env, wait_for  # noqa: F401  (ship_env is a fixture)


# ------------------------------------------------------------------ units
def test_report_questions_key_and_heuristic():
    body = {"summary": "s", "fixed": [], "questions": ["Which table do you mean: drills or practice_runs?"]}
    r = parse_ship_report("ok\n```ship-report\n" + json.dumps(body) + "\n```")
    assert r.questions == ["Which table do you mean: drills or practice_runs?"]
    # explicit empty list wins over prose
    r = parse_ship_report("Should I also migrate the old rows?\n```ship-report\n" + json.dumps({"questions": []}) + "\n```")
    assert r.questions == []
    # no key -> prose fallback; no report at all -> heuristic on the result
    r = parse_ship_report("Done.\n\nShould I also update the seed data?\n```ship-report\n{\"summary\": \"x\"}\n```")
    assert r.questions == ["Should I also update the seed data?"]
    r = parse_ship_report("I looked at both tables.\n\nWhich one do you mean, drills or practice_runs? Both have a score.")
    assert r.questions == ["Which one do you mean, drills or practice_runs?"]


def test_trailing_questions_only_last_paragraph_and_addressed_to_user():
    assert trailing_questions("Why did it fail? Turned out to be a typo.\n\nAll fixed and committed.") == []
    assert trailing_questions("Fixed.\n\nWhy did this ever work?") == []  # rhetorical, not to the user
    assert trailing_questions("Fixed.\n\n```py\nok = input('do you want this?')\n```") == []  # code ignored
    assert trailing_questions("Fixed.\n\n- Want me to push it?\n- Or should I keep going?") == [
        "Want me to push it?", "Or should I keep going?"]
    assert trailing_questions(None) == [] and trailing_questions("") == []


def test_ready_message_lists_questions():
    cfg = ProjectConfig(id="pantheon", name="Pantheon", path="/x")
    st = ShipState(project_id="pantheon", report=ShipReport(questions=["Which table do you mean?"]))
    m = ready_message(cfg, st)
    assert "**Claude needs your answer** (reply with `@pantheon …`)" in m and "- Which table do you mean?" in m


def test_ship_attention_mapping():
    t = now()
    st = ShipState(project_id="p", stage="ready_to_push", commits_ahead=2, ready_notice=True,
                   local_url="http://localhost:3000", report=ShipReport(summary="Fixed the countdown."),
                   questions=["Which one?", "And this?"],
                   steps=[ShipStep(name="agent", status="ok", finished_at=t)])
    items = {a.kind: a for a in ship_attention(st, "P")}
    assert set(items) == {"ready_to_push", "task_done", "needs_answer"}
    assert items["ready_to_push"].message == "2 commits ready to push" and items["ready_to_push"].url.endswith(":3000")
    assert items["task_done"].message == "Fixed the countdown."
    assert items["needs_answer"].message == "Which one? (+1 more)" and items["needs_answer"].created_at == t
    st = ShipState(project_id="p", stage="checks_failed",
                   steps=[ShipStep(name="npm run lint", status="failed", detail="boom")])
    assert [(a.kind, a.message) for a in ship_attention(st, "P")] == [("checks_failed", "Checks failed: npm run lint")]
    st = ShipState(project_id="p", stage="failed", steps=[ShipStep(name="pull", status="failed", detail="not ff")])
    assert [(a.kind, a.message) for a in ship_attention(st, "P")] == [("agent_failed", "pull failed: not ff")]
    assert ship_attention(ShipState(project_id="p"), "P") == []


# ------------------------------------------------------------------ integration
def _attention(c, pid="shipdemo"):
    p = next(p for p in c.get("/api/projects").json() if p["id"] == pid)
    return {a["kind"]: a for a in p["attention"]}, [a["kind"] for a in p["attention"]]


def test_run_with_question_glows_and_clears(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_FINAL", "Fixed the score card.\n\nWhich table do you mean: drills or practice_runs?")
    c, _ = make_client(ship_env)
    orch = c.app.state.orch
    events = []

    async def grab(e):
        if e.type == "project.updated":
            events.append(e)

    orch.bus.subscribe(grab)
    try:
        assert c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "fix the score"}).status_code == 200
        st = wait_for(lambda: (s := ship(c))["stage"] in ("ready_to_push", "failed", "checks_failed") and s)
        assert st["stage"] == "ready_to_push" and st["ready_notice"] is True
        assert st["questions"] == ["Which table do you mean: drills or practice_runs?"]
        hist = c.get("/api/chat/history", params={"conversation_id": "chat-shipdemo"}).json()  # no origin -> project chat
        assert "**Claude needs your answer**" in hist[-1]["content"]

        items, order = _attention(c)
        assert order == ["needs_answer", "ready_to_push", "task_done"]  # most urgent first
        assert items["needs_answer"]["message"] == "Which table do you mean: drills or practice_runs?"
        assert items["task_done"]["url"] == f"http://localhost:{ship_env['port']}"

        # pushed live as project.updated {project, reason: attention}; not stored as activity
        live = wait_for(lambda: [e for e in events if e.data.get("reason") == "attention"
                                 and len(e.data["project"]["attention"]) == 3])
        assert live[-1].data["project"]["id"] == "shipdemo"
        assert not [e for e in orch.db.list_events(limit=200) if e.type == "project.updated"]

        # dismiss one kind at a time
        p = c.post("/api/projects/shipdemo/attention/clear", json={"kind": "needs_answer"}).json()
        assert [a["kind"] for a in p["attention"]] == ["ready_to_push", "task_done"]
        assert ship(c)["questions"] == []
        p = c.post("/api/projects/shipdemo/attention/clear", json={"kind": "task_done"}).json()
        assert [a["kind"] for a in p["attention"]] == ["ready_to_push"] and ship(c)["ready_notice"] is False
        p = c.post("/api/projects/shipdemo/attention/clear", json={"kind": "ready_to_push"}).json()
        assert p["attention"] == [] and ship(c)["stage"] == "ready_to_push"  # stage untouched, just quiet
        assert json.loads((ship_env["data"] / "attention.json").read_text())["shipdemo"]["ready_to_push"]
        assert c.get("/api/projects/shipdemo/attention").json() == []
        assert c.post("/api/projects/nope/attention/clear", json={}).status_code == 404
        assert c.post("/api/projects/shipdemo/attention/clear", json={"kind": "bogus"}).status_code == 422
    finally:
        c.__exit__(None, None, None)


def test_chat_message_to_project_answers_questions(ship_env):
    c, _ = make_client(ship_env)
    orch = c.app.state.orch
    try:
        cfg = orch.project_config("shipdemo")
        orch.ship.state(cfg).questions = ["Which table?"]
        assert "needs_answer" in _attention(c)[0]
        # a status question about the project is not an answer
        c.post("/api/chat", json={"message": "/status"})
        assert "needs_answer" in _attention(c)[0]
        # a message routed to the project answers them (ChatService runs this after every reply)
        decision = RouterDecision(project="shipdemo", intent="simple_question")
        c.portal.call(_update, orch, decision, ChatMessage(role="assistant", content="ok"))
        assert "needs_answer" not in _attention(c)[0] and ship(c)["questions"] == []
    finally:
        c.__exit__(None, None, None)


async def _update(orch, decision, reply):
    from tanayos_orchestrator.chat import ChatService

    await ChatService(orch)._update_attention(decision, reply)


def test_unclicked_suggestion_needs_confirmation(client):
    orch = client.app.state.orch
    t = now()
    route = RouterDecision(project="demo", intent="coding_task")
    orch.db.save_chat(ChatMessage(conversation_id="c1", role="user", content="demo looks weird", created_at=t))
    orch.db.save_chat(ChatMessage(conversation_id="c1", role="assistant", content="Start Claude on it?", route=route,
                                  created_at=t + timedelta(seconds=1), suggested_command="/start demo fix the layout",
                                  suggested_label="Start Claude on Demo"))
    items, order = _attention(client, "demo")
    assert order == ["needs_confirmation"]
    a = items["needs_confirmation"]
    assert a["command"] == "/start demo fix the layout" and a["conversation_id"] == "c1"
    assert a["message"] == "Start Claude on Demo?" and a["label"] == "Start Claude on Demo"
    assert _attention(client, "plain")[1] == []

    # a later user message in that conversation (e.g. the click) answers it
    orch.db.save_chat(ChatMessage(conversation_id="c1", role="user", content="no thanks", created_at=t + timedelta(seconds=2)))
    assert _attention(client, "demo")[1] == []

    # a new suggestion glows again; dismissing hides only that one
    orch.db.save_chat(ChatMessage(conversation_id="c2", role="assistant", content="Start?", created_at=t + timedelta(seconds=3),
                                  suggested_command="/start sandbox other thing"))  # alias resolves to demo
    assert _attention(client, "demo")[1] == ["needs_confirmation"]
    p = client.post("/api/projects/demo/attention/clear", json={}).json()
    assert p["attention"] == []
    orch.db.save_chat(ChatMessage(conversation_id="c2", role="assistant", content="Start?", created_at=t + timedelta(seconds=4),
                                  suggested_command="/start demo third thing"))
    assert _attention(client, "demo")[1] == ["needs_confirmation"]

    # stale suggestions (older than 48h) don't glow
    orch.db.save_chat(ChatMessage(conversation_id="c3", role="assistant", content="Start?", created_at=t - timedelta(days=3),
                                  suggested_command="/start plain x"))
    assert _attention(client, "plain")[1] == []
