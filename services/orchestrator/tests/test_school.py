"""School deadlines: ICS parsing, course codes, Gradescope sync, dedupe, reminders, Todoist push, chat, context.
No network: the Brightspace fetch is monkeypatched."""
from __future__ import annotations

import asyncio
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tanayos_orchestrator.integrations import school, school_ics
from tanayos_orchestrator.integrations.school_store import Deadline, SchoolStore, iso, merge, parse_iso

UTC = timezone.utc


def run(coro):
    return asyncio.run(coro)
ET = school_ics.ZoneInfo("America/Indiana/Indianapolis")


@pytest.fixture(autouse=True)
def _school_env(monkeypatch, tmp_path):
    monkeypatch.setenv("TANAYOS_SCHOOL_TZ", "America/Indiana/Indianapolis")
    monkeypatch.setenv("TANAYOS_SECRETS_FILE", "1")
    monkeypatch.setenv("TANAYOS_DATA_DIR", str(tmp_path / "data"))
    school._stores.clear()
    yield
    for st in school._stores.values():
        st.close()
    school._stores.clear()


def fake_orch(tmp_path: Path):
    return types.SimpleNamespace(settings=types.SimpleNamespace(data_dir=tmp_path / "data",
                                                                cors_origins=["http://127.0.0.1:4100"]))


ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//D2L//Calendar//EN\r
BEGIN:VTIMEZONE\r
TZID:America/Indiana/Indianapolis\r
END:VTIMEZONE\r
BEGIN:VEVENT\r
UID:6606_1@purdue.brightspace.com\r
SUMMARY:Homework 3 - Due\r
LOCATION:CS 37300-LEC Fall 2026 Data Mining and Machine Learning\r
DTSTART;TZID=America/Indiana/Indianapolis:20261016T235900\r
DTEND;TZID=America/Indiana/Indianapolis:20261016T235900\r
DESCRIPTION:Submit on Gradescope.\\nView: https://purdue.brightspace.com/d2l/le/c\r
 alendar/123/event/1\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:6606_2@purdue.brightspace.com\r
SUMMARY:Homework 3 - Available\r
LOCATION:CS 37300-LEC Fall 2026\r
DTSTART:20261009T130000Z\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:7000_1@purdue.brightspace.com\r
SUMMARY:Quiz 4 - Availability Ends\r
LOCATION:CS 47100 Intro to AI\r
DTSTART:20261012T035900Z\r
URL:https://purdue.brightspace.com/d2l/lms/quizzing/user/quiz_summary.d2l?qi=1\r
BEGIN:VALARM\r
TRIGGER:-PT15M\r
SUMMARY:alarm summary ignored\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:7000_2@purdue.brightspace.com\r
SUMMARY:Midterm Exam 1\r
LOCATION:CS47100\r
DTSTART;VALUE=DATE:20261020\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:7000_3@purdue.brightspace.com\r
SUMMARY:Lecture\r
LOCATION:CS 47100\r
DTSTART:20261013T150000Z\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:8000_1@purdue.brightspace.com\r
SUMMARY:Weekly discussion post\\, week N - Due\r
LOCATION:ENGL 10600\r
DTSTART;TZID=America/Indiana/Indianapolis:20261011T235900\r
RRULE:FREQ=WEEKLY;COUNT=3\r
END:VEVENT\r
END:VCALENDAR\r
"""

NOW = datetime(2026, 10, 10, 16, 0, tzinfo=UTC)  # Sat Oct 10 2026, noon Eastern


# ------------------------------------------------------------------ parsing


def test_parse_ics_basics():
    evs = school_ics.parse_ics(ICS, ET)
    by = {e.uid: e for e in evs}
    hw = by["6606_1@purdue.brightspace.com"]
    assert hw.summary == "Homework 3 - Due"
    assert hw.start == datetime(2026, 10, 17, 3, 59, tzinfo=UTC)  # 23:59 EDT
    assert "https://purdue.brightspace.com/d2l/le/calendar/123/event/1" in hw.description  # folded line rejoined
    assert "\n" in hw.description  # \n escape
    q = by["7000_1@purdue.brightspace.com"]
    assert q.summary == "Quiz 4 - Availability Ends"  # VALARM summary didn't leak in
    assert q.url.startswith("https://purdue.brightspace.com/")
    ex = by["7000_2@purdue.brightspace.com"]
    assert ex.all_day and ex.start == datetime(2026, 10, 20, 23, 59, tzinfo=ET).astimezone(UTC)
    assert by["8000_1@purdue.brightspace.com"].summary == "Weekly discussion post, week N - Due"


def test_rrule_weekly_count_and_window():
    ev = next(e for e in school_ics.parse_ics(ICS, ET) if e.rrule)
    occ = school_ics.expand(ev, NOW - timedelta(days=30), NOW + timedelta(days=60))
    assert [s.astimezone(ET).day for s, _ in occ] == [11, 18, 25]
    occ2 = school_ics.expand(ev, NOW + timedelta(days=5), NOW + timedelta(days=60))
    assert len(occ2) == 2
    daily = school_ics.IcsEvent(uid="d", start=NOW, rrule="FREQ=DAILY;INTERVAL=2;UNTIL=20261016T000000Z")
    assert len(school_ics.expand(daily, NOW - timedelta(days=1), NOW + timedelta(days=30))) == 3
    weekly = school_ics.IcsEvent(uid="w", start=datetime(2026, 10, 12, 14, tzinfo=UTC), rrule="FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4")
    days = [s.weekday() for s, _ in school_ics.expand(weekly, NOW, NOW + timedelta(days=30))]
    assert days == [0, 2, 0, 2]


@pytest.mark.parametrize("raw,code", [("CS 37300", "CS373"), ("CS37300", "CS373"), ("CS373", "CS373"),
                                      ("cs 373", "CS373"), ("MA-26100", "MA261"), ("HW 300", None)])
def test_normalize_code(raw, code):
    assert school_ics.normalize_code(raw) == code


def test_find_codes_and_classify():
    assert school_ics.find_codes("Fall 2026 CS 37300-LEC-001 and STAT 35000, room 101") == ["CS373", "STAT350"]
    assert school_ics.find_codes("when is my cs373 homework due", upper_only=False) == ["CS373"]
    assert school_ics.classify("Midterm 2") == "exam"
    assert school_ics.classify("Quiz 4") == "quiz"
    assert school_ics.classify("Week 3 discussion post") == "discussion"
    assert school_ics.classify("HW3") == "assignment"
    assert school_ics.classify("Final Project") == "assignment"
    assert school_ics.clean_title("Homework 3 - Due") == ("Homework 3", "deadline")
    assert school_ics.clean_title("Homework 3 - Available")[1] == "start"
    assert school_ics.normalize_title("Homework 03 - Due") == school_ics.normalize_title("HW3")
    assert school_ics.normalize_title("CS 37300 HW 3 (written)", "CS373") == "hw3"


def test_deadlines_from_ics():
    items = school.deadlines_from_ics(ICS, now=NOW, tz=ET)
    titles = sorted((d.course, d.title, d.type) for d in items)
    assert ("CS373", "Homework 3", "assignment") in titles
    assert ("CS471", "Quiz 4", "quiz") in titles
    assert ("CS471", "Midterm Exam 1", "exam") in titles
    assert not any(t == "Lecture" for _, t, _ in titles)  # not a deadline
    assert not any("Available" in d.title for d in items)
    assert sum(1 for d in items if d.course == "ENGL106") == 3
    hw = next(d for d in items if d.title == "Homework 3")
    assert hw.url.startswith("https://purdue.brightspace.com/d2l/le/calendar/123")
    assert len({d.uid for d in items}) == len(items)


# ------------------------------------------------------------------ store + merge


def _d(uid, source, course, title, due, **kw):
    return Deadline(uid=uid, source=source, course=course, title=title, type=kw.pop("type", "assignment"),
                    due_at=due, **kw)


def test_merge_dedupes_across_sources(tmp_path):
    st = SchoolStore(tmp_path / "s.sqlite")
    due = datetime(2026, 10, 17, 3, 59, tzinfo=UTC)
    st.replace_source("brightspace", [_d("bs:1", "brightspace", "CS373", "Homework 3", due, url="https://b"),
                                      _d("bs:2", "brightspace", "CS471", "Homework 3", due)])
    st.replace_source("gradescope", [_d("gs:9:1", "gradescope", "CS373", "HW3", due + timedelta(minutes=1),
                                        submitted=True, url="https://www.gradescope.com/x", scope="9")], scopes=["9"])
    items = merge(st.rows())
    assert len(items) == 2
    cs373 = next(i for i in items if i["course"] == "CS373")
    assert cs373["sources"] == ["brightspace", "gradescope"] and cs373["submitted"] and cs373["done"]
    assert cs373["url"] == "https://www.gradescope.com/x"
    assert cs373["due_at"] == iso(due)
    # a full re-sync of course 9 without the assignment removes it; other scopes are untouched
    res = st.replace_source("gradescope", [], scopes=["9"])
    assert res["removed"] == 1 and st.count("gradescope") == 0 and st.count("brightspace") == 2
    st.close()


# ------------------------------------------------------------------ API


def test_brightspace_endpoint_and_status(client, monkeypatch):
    calls = []

    async def fake_fetch(url):
        calls.append(url)
        return ICS

    monkeypatch.setattr(school, "fetch_ics", fake_fetch)
    monkeypatch.setattr(school, "utcnow", lambda: NOW)
    monkeypatch.setattr("tanayos_orchestrator.integrations.school_store.utcnow", lambda: NOW)
    r = client.post("/api/integrations/school/brightspace", json={"url": "http://insecure.example/feed.ics"})
    assert r.status_code == 422
    url = "webcal://purdue.brightspace.com/d2l/le/calendar/feed/user/feed.ics?token=SECRET123"
    r = client.post("/api/integrations/school/brightspace", json={"url": url})
    assert r.status_code == 200, r.text
    body = r.json()
    assert calls == [url.replace("webcal://", "https://")]
    assert body["brightspace"]["configured"] and body["brightspace"]["host_ok"]
    assert "SECRET123" not in r.text  # never echo the secret token
    assert body["brightspace"]["count"] >= 5
    from tanayos_orchestrator import secrets_store
    assert secrets_store.get_secret("school:brightspace_ical") == url.replace("webcal://", "https://")

    d = client.get("/api/integrations/school/deadlines").json()
    assert "CS373" in d["courses"] and all("overdue" in i for i in d["deadlines"])

    async def bad_fetch(url):
        raise RuntimeError("Brightspace answered HTTP 403 — the feed link may have been reset")

    monkeypatch.setattr(school, "fetch_ics", bad_fetch)
    r = client.post("/api/integrations/school/brightspace/sync")
    assert r.status_code == 200 and r.json()["brightspace"]["ok"] is False
    assert r.json()["brightspace"]["count"] >= 5  # a failed sync keeps the old deadlines

    r = client.delete("/api/integrations/school/brightspace")
    assert r.json()["brightspace"]["configured"] is False and r.json()["brightspace"]["count"] == 0
    assert secrets_store.get_secret("school:brightspace_ical") is None


GS_PAYLOAD = {
    "page": "course",
    "courses": [{"id": "812345", "code": "CS 37300", "name": "Data Mining", "term": "Fall 2026"}],
    "complete_course_ids": ["812345"],
    "assignments": [
        {"course_id": "812345", "assignment_id": "5001", "title": "HW3", "due_at": "2026-10-16 23:59:00 -0400",
         "status": "Submitted", "url": "https://www.gradescope.com/courses/812345/assignments/5001/submissions/1"},
        {"course_id": "812345", "assignment_id": "5002", "title": "HW4", "due_text": "Oct 23 at 11:59PM",
         "status": "No Submission", "url": "https://evil.example/phish"},
        {"course_id": "812345", "assignment_id": "5003", "title": "Exam 1 (in class)", "status": "10.0 / 12.0",
         "due_at": "2026-10-01T20:00:00-04:00"},
        {"course_id": "812345", "title": "No due date", "status": ""},
    ],
}


def test_gradescope_sync(client, monkeypatch):
    monkeypatch.setattr(school, "utcnow", lambda: NOW)
    r = client.post("/api/integrations/school/gradescope/sync", json=GS_PAYLOAD,
                    headers={"Origin": "https://www.gradescope.com"})
    assert r.status_code == 403  # pages can't post directly; only the extension's service worker
    r = client.post("/api/integrations/school/gradescope/sync", json=GS_PAYLOAD,
                    headers={"Origin": "chrome-extension://abcdefghijklmnop"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["stored"] == 3 and j["skipped_no_due"] == 1
    orch = client.app.state.orch
    rows = {d.title: d for d in school.store(orch).rows()}
    assert rows["HW3"].submitted and rows["HW3"].course == "CS373"
    assert rows["HW3"].due_at == datetime(2026, 10, 17, 3, 59, tzinfo=UTC)
    assert not rows["HW4"].submitted and rows["HW4"].url == ""  # non-Gradescope link dropped
    assert rows["HW4"].due_at.astimezone(ET).strftime("%m-%d %H:%M") == "10-23 23:59"
    assert rows["Exam 1 (in class)"].submitted and rows["Exam 1 (in class)"].type == "exam"
    st = client.get("/api/integrations/school/status").json()
    assert st["gradescope"]["last_sync"] and st["gradescope"]["count"] == 3
    assert st["gradescope"]["courses"][0]["code"] == "CS373"


def test_settings_and_done(client):
    r = client.patch("/api/integrations/school/settings", json={"reminders_hours": [3, 24, 72, 1], "todoist": True})
    assert r.json()["reminders_hours"] == [72, 24, 3, 1] and r.json()["todoist"] is True
    assert client.patch("/api/integrations/school/settings", json={"reminders_hours": [-1]}).status_code == 422
    assert client.post("/api/integrations/school/deadlines/done", json={"key": "CS373|hw3|2026-10-17"}).json()["done"]


# ------------------------------------------------------------------ reminders / Todoist


def _seed(orch, now):
    st = school.store(orch)
    st.replace_source("brightspace", [
        _d("bs:a", "brightspace", "CS373", "Homework 3", now + timedelta(days=4)),
        _d("bs:b", "brightspace", "CS471", "Quiz 4", now + timedelta(hours=2), type="quiz"),
        _d("bs:c", "brightspace", "CS373", "Homework 2", now - timedelta(hours=5)),
        _d("bs:d", "brightspace", "ENGL106", "Essay 1", now + timedelta(hours=20), url="https://purdue.brightspace.com/x"),
    ])
    st.replace_source("gradescope", [
        _d("gs:1:4", "gradescope", "CS471", "Quiz 4", now + timedelta(hours=2, minutes=1), submitted=True, scope="1"),
        _d("gs:1:5", "gradescope", "CS471", "Project 1", now + timedelta(hours=60), scope="1"),
    ], scopes=["1"])
    return st


def test_reminders_thresholds_and_restart_dedupe(tmp_path, monkeypatch):
    sent_calls = []
    monkeypatch.setattr(school, "_notify", lambda *a, **k: sent_calls.append((a, k)) or True)
    orch = fake_orch(tmp_path)
    now = NOW
    _seed(orch, now)
    sent = school.check_reminders(orch, now=now)
    # Essay 1 (20 h → 1-day reminder), Project 1 (60 h → 3-day). Quiz 4 submitted on Gradescope → none.
    assert sorted((s["title"], s["hours"]) for s in sent) == [("CS471 · Project 1", 72), ("ENGL106 · Essay 1", 24)]
    assert sent_calls[1][1]["open_url"] == "https://purdue.brightspace.com/x" or sent_calls[0][1]["open_url"]
    assert school.check_reminders(orch, now=now + timedelta(minutes=5)) == []
    # "restart": a fresh store object on the same file still remembers
    school._stores.clear()
    assert school.check_reminders(orch, now=now + timedelta(minutes=10)) == []
    # Essay 1 later crosses 3 h → one more; Homework 3 crosses 3 days
    later = school.check_reminders(orch, now=now + timedelta(hours=18))
    assert [(s["title"], s["hours"]) for s in later] == [("ENGL106 · Essay 1", 3)]
    later = school.check_reminders(orch, now=now + timedelta(hours=25))
    assert [(s["title"], s["hours"]) for s in later] == [("CS373 · Homework 3", 72)]
    # down for days: only the most imminent threshold fires once
    st = school.store(orch)
    st.replace_source("brightspace", [_d("bs:z", "brightspace", "MA261", "WebWork 7", now + timedelta(hours=2))])
    late = school.check_reminders(orch, now=now)
    assert [(s["title"], s["hours"]) for s in late] == [("MA261 · WebWork 7", 3)]
    # manual done → nothing; notifications off → nothing
    st.replace_source("brightspace", [_d("bs:y", "brightspace", "MA261", "WebWork 8", now + timedelta(hours=1))])
    key = next(i["key"] for i in school.merged(orch, now=now) if i["title"] == "WebWork 8")
    st.set_done(key, True)
    assert school.check_reminders(orch, now=now) == []
    st.update_settings({"notifications": False})
    st.replace_source("brightspace", [_d("bs:x", "brightspace", "MA261", "WebWork 9", now + timedelta(hours=1))])
    assert school.check_reminders(orch, now=now) == []


def test_todoist_push(tmp_path, monkeypatch):
    orch = fake_orch(tmp_path)
    st = _seed(orch, NOW)
    calls = []

    async def add_task(orch, content, *, due_datetime=None, description="", source=None, source_id=None):
        calls.append({"content": content, "due": due_datetime, "source": source, "source_id": source_id})
        return {"id": f"t{len(calls)}"}

    fake = types.SimpleNamespace(add_task=add_task)
    monkeypatch.setattr(school, "_todoist_add", lambda: fake.add_task)
    assert run(school.push_todoist(orch, now=NOW)) == []  # setting off
    st.update_settings({"todoist": True})
    pushed = run(school.push_todoist(orch, now=NOW))
    assert {c["content"] for c in calls} == {"CS373 Homework 3", "ENGL106 Essay 1", "CS471 Project 1"}
    assert all(c["source"] == "school" and c["source_id"] for c in calls)
    assert len(pushed) == 3
    assert run(school.push_todoist(orch, now=NOW)) == []  # deduped
    monkeypatch.setattr(school, "_todoist_add", lambda: None)
    st.replace_source("brightspace", [_d("bs:new", "brightspace", "CS373", "HW5", NOW + timedelta(days=2))])
    assert run(school.push_todoist(orch, now=NOW)) == []  # todoist missing → graceful no-op


# ------------------------------------------------------------------ chat / briefing / context


def test_chat_detection():
    yes = ["what's due this week", "when is my CS373 homework due", "any deadlines tomorrow", "anything overdue?",
           "do I have any exams next week", "cs471 quiz this week?"]
    no = ["fix the due date bug in pantheon's api", "what is 2+2", "explain gradient descent", "due to the rain we stayed in",
          "implement deadline reminders in the dashboard"]
    assert all(school._wants(m) for m in yes), [m for m in yes if not school._wants(m)]
    assert not any(school._wants(m) for m in no), [m for m in no if school._wants(m)]


def test_answers(tmp_path, monkeypatch):
    orch = fake_orch(tmp_path)
    assert "Brightspace" in school.answer(orch, "what's due this week", now=NOW)  # nothing synced yet
    _seed(orch, NOW)  # NOW = Sat noon ET
    week = school.answer(orch, "what's due this week", now=NOW)
    assert "Quiz 4" in week and "Essay 1" in week and "✓ submitted" in week
    assert "Homework 3" not in week  # Wed, next week
    hw = school.answer(orch, "when is my CS373 homework due", now=NOW)
    assert hw.startswith("Your next CS373 assignment is **Homework 3**")
    tmr = school.answer(orch, "any deadlines tomorrow", now=NOW)
    assert "Essay 1" in tmr and "Quiz 4" not in tmr
    od = school.answer(orch, "anything overdue?", now=NOW)
    assert "Homework 2" in od and "overdue" in od
    none = school.answer(orch, "any MA261 deadlines tomorrow", now=NOW)
    assert none.startswith("Nothing MA261 due tomorrow")


def test_handle_chat_claims(client, monkeypatch):
    from tanayos_core.models import ChatRequest
    orch = client.app.state.orch
    _seed(orch, school.utcnow())
    req = ChatRequest(message="what's due this week", conversation_id="chat-general")
    reply = run(school.handle_chat(orch, req, types.SimpleNamespace(intent="general_question")))
    assert reply is not None and reply.provider == "system" and "due" in reply.content
    assert run(school.handle_chat(orch, ChatRequest(message="hello there"), types.SimpleNamespace(intent="x"))) is None


def test_chat_endpoint_routes_to_school(client):
    orch = client.app.state.orch
    _seed(orch, school.utcnow())
    r = client.post("/api/chat", json={"message": "when is my CS471 quiz due", "conversation_id": "chat-general"})
    assert r.status_code == 200, r.text
    assert "Quiz 4" in r.json()["content"]


def test_briefing_and_context(tmp_path, monkeypatch):
    orch = fake_orch(tmp_path)
    assert run(school.briefing(orch)) is None
    assert school.context(orch, topic="class-cs373") == ""
    monkeypatch.setattr(school, "utcnow", lambda: NOW)
    _seed(orch, NOW)
    b = run(school.briefing(orch))
    assert b["title"] == "Due soon" and any("Essay 1" in ln for ln in b["lines"])
    assert not any("Quiz 4" in ln for ln in b["lines"])  # submitted
    ctx = school.context(orch, topic="class-cs373", message="help me study")
    assert ctx.startswith("CS373 upcoming deadlines") and "Homework 3" in ctx and "Essay 1" not in ctx
    assert "OVERDUE" in ctx  # Homework 2
    assert "CS471" in school.context(orch, topic="general", message="explain the CS471 project")
    assert school.context(orch, topic="pantheon", message="fix the login page") == ""
    checks = school.doctor(orch)
    assert {c["name"] for c in checks} == {"Brightspace calendar feed", "Gradescope sync (extension)"}


def test_parse_gs_due_variants(monkeypatch):
    monkeypatch.setattr(school, "utcnow", lambda: NOW)
    assert school.parse_gs_due("2026-10-16 23:59:00 -0400") == datetime(2026, 10, 17, 3, 59, tzinfo=UTC)
    assert school.parse_gs_due("2026-10-16T23:59:00Z") == datetime(2026, 10, 16, 23, 59, tzinfo=UTC)
    assert school.parse_gs_due("Jan 5 at 9:00AM").year == 2027  # inferred next year
    assert school.parse_gs_due("whenever") is None
    assert parse_iso(iso(NOW)) == NOW


def test_gradescope_course_page_uses_dashboard_codes(client):
    h = {"Origin": "chrome-extension://abc"}
    dash = {"page": "dashboard", "courses": [{"id": "77", "code": "CS 47100", "name": "Intro to AI", "term": "Fall 2026"}]}
    assert client.post("/api/integrations/school/gradescope/sync", json=dash, headers=h).status_code == 200
    page = {"page": "course", "courses": [{"id": "77", "code": "", "name": ""}], "complete_course_ids": ["77"],
            "assignments": [{"course_id": "77", "assignment_id": "1", "title": "PA1",
                             "due_at": "2026-10-20 23:59:00 -0400", "status": "No Submission"}]}
    assert client.post("/api/integrations/school/gradescope/sync", json=page, headers=h).json()["stored"] == 1
    orch = client.app.state.orch
    assert [d.course for d in school.store(orch).rows()] == ["CS471"]
    st = client.get("/api/integrations/school/status").json()["gradescope"]
    assert st["courses"][0]["code"] == "CS471" and st["courses"][0]["synced_at"]


def test_todoist_real_signature(tmp_path, monkeypatch):
    orch = fake_orch(tmp_path)
    st = _seed(orch, NOW)
    st.update_settings({"todoist": True})
    got = []

    async def add_task(orch, content, *, description="", project=None, labels=None, due_string=None, due_date=None,
                       priority=None, source=None, source_id=None, task_id=None):
        got.append(dict(content=content, due_string=due_string, labels=labels, source=source, source_id=source_id))
        return {"id": "x"}

    monkeypatch.setattr(school, "_todoist_add", lambda: add_task)
    run(school.push_todoist(orch, now=NOW))
    essay = next(g for g in got if g["content"] == "ENGL106 Essay 1")
    assert essay["due_string"] == (NOW + timedelta(hours=20)).astimezone(ET).strftime("%Y-%m-%d %H:%M")
    assert essay["labels"] == ["school", "ENGL106"] and essay["source"] == "school"
