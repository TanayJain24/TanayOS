"""Daily briefing + weekly technical summary (integrations/briefing*.py). Models are always mocked: the Claude CLI
runner (`briefing_writers._exec`) is patched, the fallback answerer has no Gemini/Ollama, notifications are recorded."""
import json
from datetime import datetime, timedelta

import pytest
from tanayos_core.models import Agent, Event, ReportItem, ShipReport, ShipState, now

from tanayos_orchestrator import integrations
from tanayos_orchestrator.integrations import briefing as B
from tanayos_orchestrator.integrations import briefing_common as common
from tanayos_orchestrator.integrations import briefing_daily as daily
from tanayos_orchestrator.integrations import briefing_weekly as weekly
from tanayos_orchestrator.integrations import briefing_writers as writers

LOCAL_TZ = datetime.now().astimezone().tzinfo


def L(*a):
    return datetime(*a, tzinfo=LOCAL_TZ)


@pytest.fixture()
def notes(monkeypatch):
    sent = []
    monkeypatch.setattr(common.core_notify, "macos_notify", lambda title, msg, **kw: sent.append((title, msg, kw)) or True)
    return sent


@pytest.fixture()
def sections(monkeypatch):
    secs = [
        {"title": "Calendar", "lines": ["09:30 CS 373 lecture", "14:00 1:1 with advisor", "16:00 Gym"],
         "priority": 10, "headline": "3 meetings", "source": "google"},
        {"title": "Email", "lines": ["Reply to Prof. Smith about the extension"], "priority": 20,
         "headline": "2 emails to reply", "source": "gmail"},
        {"title": "Deadlines", "items": [{"title": "CS 381 HW4 due 23:59"}], "priority": 15,
         "headline": "1 deadline today", "source": "school"},
    ]

    async def fake(orch):
        return [dict(s) for s in secs]

    monkeypatch.setattr(integrations, "briefing_sections", fake)
    return secs


@pytest.fixture()
def no_claude(monkeypatch):
    async def boom(*a, **kw):
        raise AssertionError("tests must not run the Claude CLI")

    monkeypatch.setattr(writers, "_exec", boom)
    monkeypatch.setattr(writers, "_claude_bin", lambda orch: None)


@pytest.fixture(autouse=True)
def _reset_job():
    weekly.JOB.status = {"running": False}
    yield


def orch_of(client):
    return client.app.state.orch


def seed_run(orch, *, pid="demo", agent_id="agent-1", ts=None):
    ts = ts or now()
    a = Agent(id=agent_id, project_id=pid, working_directory="/tmp", task="Fix the race countdown that never starts")
    orch.db.save_agent(a)
    rep = ShipReport(summary="Countdown fixed.", fixed=[ReportItem(title="Countdown starts", files=["race.py"]),
                                                        ReportItem(title="Port wait", files=["start.sh"])],
                     not_fixed=[ReportItem(title="Lap timer", blocker="needs Docker")], commits=["abc123 Fix countdown"])
    st = ShipState(project_id=pid, stage="ready_to_push", agent_id=agent_id, report=rep)
    orch.db.save_event(Event(type="ship.updated", ts=ts, project_id=pid, data=st.model_dump(mode="json")))
    orch.db.save_event(Event(type="agent.completed", ts=ts, project_id=pid, agent_id=agent_id,
                             data={"summary": "done", "total_cost_usd": 0.42}))


# ------------------------------------------------------------------ schedule units
def test_daily_due_once_per_day_and_after_sleep():
    s = common._merge(common.DEFAULT_SETTINGS, {})
    assert not common.daily_due(L(2026, 10, 9, 7, 59), s, {})
    assert common.daily_due(L(2026, 10, 9, 8, 0), s, {})
    assert common.daily_due(L(2026, 10, 9, 13, 5), s, {})  # Mac slept through 8:00 → first check after
    assert not common.daily_due(L(2026, 10, 9, 13, 5), s, {"last_daily_date": "2026-10-09"})
    assert common.daily_due(L(2026, 10, 10, 8, 1), s, {"last_daily_date": "2026-10-09"})
    s["daily"]["enabled"] = False
    assert not common.daily_due(L(2026, 10, 9, 9, 0), s, {})


def test_weekly_due_sunday_18_with_catch_up():
    s = common._merge(common.DEFAULT_SETTINGS, {})
    # 2026-10-11 is a Sunday (ISO week 41)
    assert common.weekly_due(L(2026, 10, 11, 17, 59), s, {}) is None  # last slot was a week ago
    assert common.weekly_due(L(2026, 10, 11, 18, 0), s, {}) == "2026-W41"
    assert common.weekly_due(L(2026, 10, 12, 7, 0), s, {}) == "2026-W41"  # asleep Sunday evening → Monday morning
    assert common.weekly_due(L(2026, 10, 11, 19, 0), s, {"last_weekly_week": "2026-W41"}) is None
    assert common.weekly_due(L(2026, 10, 14, 12, 0), s, {}) is None  # too late to catch up
    assert common.weekly_slot(L(2026, 10, 14, 12, 0), s) == L(2026, 10, 11, 18, 0)


def test_week_bounds_and_title():
    start, end = common.week_bounds("2026-W41")
    assert start == L(2026, 10, 5, 0, 0) and end == L(2026, 10, 12, 0, 0)
    assert weekly.week_title("2026-W41") == "Week 41 · Oct 5 – Oct 11, 2026"
    with pytest.raises(ValueError):
        common.week_bounds("2026-41")


# ------------------------------------------------------------------ settings
def test_settings_roundtrip(client):
    s = client.get("/api/integrations/briefing/settings").json()
    assert s["daily"]["time"] == "08:00" and s["weekly"]["weekday"] == 6 and s["weekly"]["time"] == "18:00"
    r = client.put("/api/integrations/briefing/settings",
                   json={"daily": {"time": "7:30", "sections": {"usage": False}}, "weekly": {"writer": "local"}})
    assert r.status_code == 200
    s = r.json()
    assert s["daily"]["time"] == "07:30" and s["daily"]["sections"] == {"usage": False}
    assert s["weekly"]["writer"] == "local" and s["daily"]["enabled"] is True
    assert client.put("/api/integrations/briefing/settings", json={"daily": {"time": "25:00"}}).status_code == 422
    assert client.put("/api/integrations/briefing/settings", json={"weekly": {"writer": "gpt"}}).status_code == 422


# ------------------------------------------------------------------ daily
def test_today_preview_composes_sections(client, sections, notes):
    orch = orch_of(client)
    seed_run(orch)
    b = client.get("/api/integrations/briefing/today").json()
    md = b["markdown"]
    assert md.startswith("# Good morning — ")
    assert "**Today:** 3 meetings · 1 deadline today · 2 emails to reply" in md
    assert "## Calendar\n- 09:30 CS 373 lecture" in md
    assert "## Deadlines\n- CS 381 HW4 due 23:59" in md  # items rendered when there are no lines
    assert "## Claude finished\n- **Demo** — Fix the race countdown that never starts: 2 fixed, 1 not fixed (needs Docker)" in md
    assert "## Claude usage" in md
    assert md.index("## Calendar") < md.index("## Deadlines") < md.index("## Email") < md.index("## Claude finished")
    assert b["notification"] == "Good morning — 3 meetings, 1 deadline today, 2 emails to reply, Claude finished 1 task"
    assert b["sent_today"] is False
    assert notes == []  # preview never notifies
    assert {"claude", "attention", "usage", "google"} <= set(b["available_sections"])


def test_section_toggles(client, sections):
    client.put("/api/integrations/briefing/settings", json={"daily": {"sections": {"gmail": False, "usage": False}}})
    md = client.get("/api/integrations/briefing/today").json()["markdown"]
    assert "## Email" not in md and "## Claude usage" not in md and "## Calendar" in md


def test_send_now_posts_to_inbox_and_notifies_once(client, sections, notes):
    r = client.post("/api/integrations/briefing/send-now").json()
    assert r["sent"] and r["conversation_id"] == "chat-topic-inbox"
    topics = {t["id"]: t for t in client.get("/api/topics").json()}
    assert topics["topic-inbox"]["title"] == "Inbox" and topics["topic-inbox"]["kind"] == "custom"
    hist = client.get("/api/chat/history", params={"conversation_id": "chat-topic-inbox"}).json()
    assert len(hist) == 1 and hist[0]["role"] == "assistant" and hist[0]["content"].startswith("# Good morning")
    assert len(notes) == 1
    assert notes[0][1] == "Good morning — 3 meetings, 1 deadline today, 2 emails to reply"
    assert client.get("/api/integrations/briefing/today").json()["sent_today"] is True


def test_inbox_reused_when_another_integration_created_it(client, notes):
    t = client.post("/api/topics", json={"title": "inbox"}).json()  # e.g. Gmail got there first
    orch = orch_of(client)
    cid = common.ensure_inbox(orch)
    assert cid == t["conversation_id"]
    assert sum(1 for x in client.get("/api/topics").json() if x["title"].lower() == "inbox") == 1


def test_ensure_inbox_race_safe(client):
    orch = orch_of(client)
    orch.db.create_topic("topic-inbox", "Inbox")  # created between our check and our insert
    real = orch.db.custom_topics
    orch.db.custom_topics = lambda: []  # our scan misses it → create hits IntegrityError → still fine
    try:
        assert common.ensure_inbox(orch) == "chat-topic-inbox"
    finally:
        orch.db.custom_topics = real


async def _noop(*a, **kw):
    return None


def test_tick_sends_daily_once(client, sections, notes, monkeypatch, no_claude):
    orch = orch_of(client)
    monkeypatch.setattr(common, "local_now", lambda: L(2026, 10, 9, 9, 15))  # a Friday, after 08:00
    started = []
    monkeypatch.setattr(weekly, "start_background", lambda o, w=None, reason="": started.append(w) or True)
    import asyncio

    did = asyncio.run(B.tick(orch))
    assert did.get("daily") is True and len(notes) == 1
    did = asyncio.run(B.tick(orch))
    assert "daily" not in did and len(notes) == 1
    assert started == []  # Friday: no weekly slot in catch-up range

    monkeypatch.setattr(common, "local_now", lambda: L(2026, 10, 11, 18, 1))  # Sunday 18:01
    did = asyncio.run(B.tick(orch))
    assert did.get("weekly") == "2026-W41" and started == ["2026-W41"]
    assert asyncio.run(B.tick(orch)).get("weekly") is None  # claimed once


# ------------------------------------------------------------------ weekly: facts + prompt
def test_parse_git_log():
    out = ("\x1eabc1234\x1fTanay\x1f2026-10-06T10:00:00-04:00\x1fAdd UDP port wait\n"
           "10\t2\tstart.sh\n120\t30\tdashboard/server.py\n-\t-\tlogo.png\n"
           "\x1edef5678\x1fTanay\x1f2026-10-07T11:00:00-04:00\x1fFix typo\n1\t1\tREADME.md\n")
    cs = weekly.parse_git_log(out)
    assert [c["sha"] for c in cs] == ["abc1234", "def5678"]
    assert cs[0]["insertions"] == 130 and cs[0]["deletions"] == 32 and cs[0]["files"] == 3
    assert cs[0]["top_files"][0] == "dashboard/server.py" and cs[0]["date"] == "2026-10-06"


def test_gather_reads_git_runs_and_decisions(client, env):
    orch = orch_of(client)
    seed_run(orch)
    from tanayos_core.models import ChatMessage

    orch.db.ensure_topic_chat("demo")
    orch.db.save_chat(ChatMessage(conversation_id="chat-demo", role="user",
                                  content="Let's go with SQLite instead of Postgres for the local cache"))
    orch.db.save_chat(ChatMessage(conversation_id="chat-demo", role="user", content="thanks!"))
    start, end = common.week_bounds(weekly.current_week())
    import asyncio

    facts = asyncio.run(weekly.gather(orch, start, min(end, common.local_now()) + timedelta(minutes=1)))
    demo = next(p for p in facts["projects"] if p["id"] == "demo")
    assert demo["git"] and [c["subject"] for c in demo["commits"]] == ["initial commit"]
    assert demo["totals"]["runs"] == 1 and demo["totals"]["fixed"] == 2
    assert demo["decisions"] == ["Let's go with SQLite instead of Postgres for the local cache"]
    assert demo["active"]
    ghost = next(p for p in facts["projects"] if p["id"] == "ghost")
    assert not ghost["active"] and not ghost["git"]
    prompt = weekly.build_prompt(facts, weekly.current_week())
    assert "### Demo" in prompt and "initial commit" in prompt and "fixed: Countdown starts" in prompt
    assert "### Ghost" not in prompt and "## Glossary" in prompt and "How I'd explain this in an interview" in prompt


def test_prompt_capped_at_30k():
    def proj(i):
        commits = [{"sha": f"{i}{j:05d}", "author": "t", "date": "2026-10-06", "subject": "x" * 150, "files": 9,
                    "insertions": j, "deletions": 1, "top_files": ["a/b/c.py"] * 4} for j in range(200)]
        return {"id": f"p{i}", "name": f"P{i}", "kind": "project", "description": "", "git": True, "commits": commits,
                "edited_files": [], "runs": [], "decisions": [], "external": [], "active": True,
                "totals": {"commits": 200, "insertions": 1, "deletions": 1, "runs": 0, "fixed": 0, "not_fixed": 0}}
    small = {**proj(9), "commits": proj(9)["commits"][:2]}
    facts = {"since": "2026-10-05", "until": "2026-10-11", "projects": [proj(1), proj(2), small], "other": []}
    prompt = weekly.build_prompt(facts, "2026-W41")
    assert len(prompt) <= weekly.MAX_INPUT_CHARS
    assert "### P1" in prompt and "### P2" in prompt and "### P9" in prompt
    assert "more lines omitted" in prompt
    assert prompt.count(small["commits"][1]["sha"]) == 1  # the small project is kept whole


# ------------------------------------------------------------------ weekly: writers
CLAUDE_BODY = ("## Demo\n**In one line:** Fixed the race start.\n### What I built\n- UDP port wait\n"
               "### How I'd explain this in an interview\n1. **Situation** … **Action** … **Result** …\n"
               "## Glossary\n- **UDP** — connectionless transport.\n")


def fake_claude(monkeypatch, calls, *, body=CLAUDE_BODY, code=0):
    async def run(argv, stdin, cwd, timeout, env):
        calls.append({"argv": argv, "stdin": stdin, "cwd": cwd, "env": env})
        return code, json.dumps({"type": "result", "is_error": code != 0, "result": body, "total_cost_usd": 0.12,
                                 "usage": {"input_tokens": 9000, "output_tokens": 1500},
                                 "modelUsage": {"claude-opus-5-5": {}}}), ""

    monkeypatch.setattr(writers, "_exec", run)
    monkeypatch.setattr(writers, "_claude_bin", lambda orch: "/usr/local/bin/claude")


def test_generate_with_claude_stores_and_announces(client, env, monkeypatch, notes):
    orch = orch_of(client)
    seed_run(orch)
    calls = []
    fake_claude(monkeypatch, calls)
    monkeypatch.setenv("CLAUDECODE", "1")
    r = client.post("/api/integrations/briefing/weekly/generate", json={"wait": True})
    assert r.status_code == 200, r.text
    out = r.json()
    week = weekly.current_week()
    assert out["week"] == week and out["provider"] == "claude" and out["model"] == "claude-opus-5-5"
    assert out["cost_usd"] == 0.12 and out["projects"] == ["Demo"]
    argv = calls[0]["argv"]
    assert argv[:2] == ["/usr/local/bin/claude", "-p"]
    for flag in (["--output-format", "json"], ["--permission-mode", "default"], ["--allowedTools", ""],
                 ["--tools", ""]):
        i = argv.index(flag[0])
        assert argv[i:i + 2] == flag
    assert "--strict-mcp-config" in argv and "CLAUDECODE" not in calls[0]["env"]
    assert "### Demo" in calls[0]["stdin"] and len(calls[0]["stdin"]) < 32_000
    md_path = env["data"] / "summaries" / f"{week}.md"
    md = md_path.read_text()
    assert md.startswith(f"# {weekly.week_title(week)}") and "written by claude (claude-opus-5-5)" in md
    assert "## Demo" in md and "_No activity: Ghost, Plain._" in md
    idx = json.loads((env["data"] / "summaries" / "index.json").read_text())
    assert idx[0]["week"] == week and idx[0]["totals"]["runs"] == 1
    lst = client.get("/api/integrations/briefing/weekly").json()
    assert lst["summaries"][0]["week"] == week and lst["status"]["ok"] is True
    got = client.get(f"/api/integrations/briefing/weekly/{week}").json()
    assert got["markdown"] == md
    assert client.get("/api/integrations/briefing/weekly/2020-W01").status_code == 404
    hist = client.get("/api/chat/history", params={"conversation_id": "chat-topic-inbox"}).json()
    assert "Weekly technical summary" in hist[-1]["content"] and f"/summary?week={week}" in hist[-1]["content"]
    assert len(notes) == 1 and notes[0][1].startswith("Weekly summary ready — 1 projects")


def test_generate_falls_back_to_facts_when_no_model(client, env, monkeypatch, notes):
    orch = orch_of(client)
    seed_run(orch)
    calls = []
    fake_claude(monkeypatch, calls, body="", code=1)
    out = client.post("/api/integrations/briefing/weekly/generate", json={"wait": True}).json()
    assert out["provider"] == "facts"
    assert any(a.startswith("claude: exit 1") for a in out["attempts"])
    assert any(a.startswith("gemini:") for a in out["attempts"]) and any(a.startswith("local:") for a in out["attempts"])
    assert "## Demo" in out["markdown"] and "`" in out["markdown"]  # facts-only body lists commits


def test_skip_claude_when_window_nearly_full(client, monkeypatch):
    orch = orch_of(client)
    calls = []
    fake_claude(monkeypatch, calls)
    from types import SimpleNamespace

    async def snap():
        return SimpleNamespace(windows=[SimpleNamespace(window="5h", percent=97.0)])

    monkeypatch.setattr(orch, "claude_snapshot", snap)
    import asyncio

    res = asyncio.run(writers.write(orch, "prompt", {"writer": "auto", "skip_claude_above_percent": 90}))
    assert calls == [] and res.provider == "facts" and "skipped" in res.attempts[0]


def test_gemini_and_local_fallback_order(client, monkeypatch):
    orch = orch_of(client)
    from types import SimpleNamespace

    class G:
        def available(self):
            return True

        async def generate(self, prompt, system, max_output_tokens=None):
            return SimpleNamespace(text="## X\nfrom gemini", model="gemini-2.5-flash", input_tokens=1, output_tokens=2)

    class Local:
        async def chat(self, messages, **kw):
            return SimpleNamespace(text="## X\nfrom qwen", model="qwen3:8b", input_tokens=1, output_tokens=2)

    monkeypatch.setattr(orch, "answerer", SimpleNamespace(gemini=G(), local=Local()))
    monkeypatch.setattr(writers, "_claude_bin", lambda o: None)
    import asyncio

    r = asyncio.run(writers.write(orch, "p", {"writer": "auto"}))
    assert r.provider == "gemini" and r.attempts == ["claude: CLI not found"]
    r = asyncio.run(writers.write(orch, "p", {"writer": "auto", "allow_gemini": False}))
    assert r.provider == "local" and r.model == "qwen3:8b"
    r = asyncio.run(writers.write(orch, "p", {"writer": "local"}))
    assert r.provider == "local"


def test_generate_conflict_and_bad_week(client, monkeypatch):
    assert client.post("/api/integrations/briefing/weekly/generate", json={"week": "nope"}).status_code == 422
    import asyncio

    async def hold():
        await weekly.JOB.lock.acquire()

    loop = asyncio.new_event_loop()
    loop.run_until_complete(hold())
    try:
        assert client.post("/api/integrations/briefing/weekly/generate", json={}).status_code == 409
    finally:
        weekly.JOB.lock.release()
        loop.close()


def test_facts_endpoint(client):
    r = client.get("/api/integrations/briefing/weekly/facts").json()
    assert r["prompt_chars"] == len(r["prompt"]) and any(p["id"] == "demo" for p in r["facts"]["projects"])


def test_project_section():
    md = "# W\n\n## Demo\n**In one line:** x\n### Trade-offs\n- y\n\n## Racing AI\nz\n## Glossary\n- t"
    assert weekly.project_section(md, "demo") == "## demo\n**In one line:** x\n### Trade-offs\n- y"
    assert weekly.project_section(md, "Racing AI").endswith("z")
    assert weekly.project_section(md, "Nope") is None


# ------------------------------------------------------------------ chat
def test_chat_brief_me(client, sections, notes):
    r = client.post("/api/chat", json={"message": "brief me"}).json()
    assert r["content"].startswith("# Good morning") and "## Calendar" in r["content"]
    assert notes == []  # chat preview doesn't notify or post to Inbox


def test_chat_what_did_i_do_this_week(client):
    seed_run(orch_of(client))
    r = client.post("/api/chat", json={"message": "what did I do this week?"}).json()
    assert "active projects" in r["content"] and "**Demo**" in r["content"] and "initial commit" in r["content"]
    assert r["suggested_command"] == "give me my weekly summary"


def test_chat_weekly_summary_returns_stored(client, monkeypatch):
    orch = orch_of(client)
    week = weekly.current_week()
    weekly.save_summary(orch, week, "# Week\n\n## Demo\nstuff\n", {"provider": "claude", "model": "m"})
    r = client.post("/api/chat", json={"message": "give me my weekly summary"}).json()
    assert r["content"] == "# Week\n\n## Demo\nstuff\n"


def test_chat_weekly_summary_starts_generation(client, monkeypatch):
    started = []
    monkeypatch.setattr(weekly, "start_background", lambda o, w=None, reason="": started.append((w, reason)) or True)
    monkeypatch.setattr(common, "local_now", lambda: L(2026, 10, 9, 12, 0))
    r = client.post("/api/chat", json={"message": "give me my weekly summary"}).json()
    assert "writing this week's interview-ready summary" in r["content"]
    assert started == [("2026-W41", "chat")]


def test_chat_explain_in_interview_uses_stored_section(client):
    orch = orch_of(client)
    weekly.save_summary(orch, "2026-W40", "# W40\n\n## Demo\n**In one line:** built X\n### How I'd explain this in an "
                                          "interview\n1. STAR\n\n## Glossary\n- a", {"provider": "claude"})
    r = client.post("/api/chat", json={"message": "How would I explain the sandbox project in an interview?"}).json()
    assert r["content"].startswith("**How I'd explain Demo in an interview**")
    assert "built X" in r["content"] and "Glossary" not in r["content"]


def test_chat_explain_fresh_with_mocked_claude(client, monkeypatch):
    orch = orch_of(client)
    seed_run(orch)
    calls = []
    fake_claude(monkeypatch, calls, body="## Demo\n### How I'd explain this in an interview\n1. fresh")
    r = client.post("/api/chat", json={"message": "how should I explain demo in an interview"}).json()
    assert "1. fresh" in r["content"] and r["provider"] == "claude"
    assert "### Demo" in calls[0]["stdin"] and "### Ghost" not in calls[0]["stdin"]


def test_chat_unrelated_not_claimed(client):
    from types import SimpleNamespace
    import asyncio

    req = SimpleNamespace(message="what's the weather like", conversation_id="chat-general")
    assert asyncio.run(B.handle_chat(orch_of(client), req, None)) is None


def test_doctor(client, monkeypatch):
    monkeypatch.setattr(writers, "_claude_bin", lambda o: None)
    checks = B.doctor(orch_of(client))
    assert [c["name"] for c in checks][:2] == ["Daily briefing schedule", "Weekly summary schedule"]
    assert checks[2]["ok"] is False and "fix" in checks[2]
