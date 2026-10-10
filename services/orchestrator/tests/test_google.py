"""Google OAuth + Calendar integration. No network (httpx.MockTransport fake Google), no real Keychain."""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from tanayos_core.models import ChatRequest
from tanayos_orchestrator import secrets_store
from tanayos_orchestrator.integrations import google, google_auth as auth, google_calendar as cal
from tanayos_orchestrator.integrations import google_chat as gchat, google_timeparse as tp

CLIENT_ID = "123-abc.apps.googleusercontent.com"
FIXED = datetime(2026, 10, 7, 10, 0).astimezone()  # a Wednesday, 10:00 local


def L(d: int, h: int, m: int = 0) -> datetime:
    """Local time on Oct d 2026."""
    return datetime(2026, 10, d, h, m).astimezone()


class FakeGoogle:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.refresh_ok = True
        self.token_n = 0
        self.users = {"code-1": "Me@Gmail.com", "code-2": "work@purdue.edu"}
        self.last_code = None
        self.events: dict[str, dict[str, dict]] = {"me@gmail.com": {}, "work@purdue.edu": {}}
        self.writes: list[tuple[str, str]] = []

    def add(self, email: str, eid: str, title: str, s: datetime, e: datetime, **kw) -> None:
        self.events[email][eid] = {"id": eid, "summary": title, "status": "confirmed", "iCalUID": f"{eid}@g",
                                   "start": {"dateTime": s.isoformat()}, "end": {"dateTime": e.isoformat()},
                                   "htmlLink": f"https://cal/{eid}", **kw}

    def _email_for(self, req: httpx.Request) -> str:
        tok = req.headers.get("authorization", "").split()[-1]
        return tok.split(":")[1]

    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        self.calls.append((req.method, url.split("?")[0]))
        if url.startswith(auth.TOKEN_URL):
            form = parse_qs(req.content.decode())
            self.token_n += 1
            if form["grant_type"] == ["authorization_code"]:
                assert form["code_verifier"][0]
                email = self.users[form["code"][0]].lower()
                return httpx.Response(200, json={
                    "access_token": f"at:{email}:{self.token_n}", "expires_in": 3599, "refresh_token": f"rt-{email}",
                    "scope": f"openid {auth.OPENID[1]} {auth.CALENDAR} {auth.GMAIL_READONLY}"})
            if not self.refresh_ok:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token expired"})
            email = form["refresh_token"][0].removeprefix("rt-")
            return httpx.Response(200, json={"access_token": f"at:{email}:{self.token_n}", "expires_in": 3599})
        if url.startswith(auth.USERINFO_URL):
            email = self._email_for(req)
            return httpx.Response(200, json={"email": email, "email_verified": True})
        if url.startswith(auth.REVOKE_URL):
            return httpx.Response(200, json={})
        if url.startswith(cal.API):
            email = self._email_for(req)
            path = url.split("?")[0][len(cal.API):]
            if path == "/users/me/calendarList":
                items = [{"id": email, "summary": email, "primary": True, "accessRole": "owner",
                          "backgroundColor": "#4986e7", "selected": True}]
                if email == "me@gmail.com":
                    items.append({"id": "holidays@group", "summary": "Holidays", "accessRole": "reader",
                                  "backgroundColor": "#16a765", "selected": True})
                return httpx.Response(200, json={"items": items})
            m = re.match(r"/calendars/([^/]+)/events(?:/([^/]+))?$", path)
            assert m, path
            cal_id, eid = m.group(1), m.group(2)
            store = self.events[email] if "holidays" not in cal_id else {}
            if req.method == "GET" and eid is None:
                q = parse_qs(urlparse(url).query)
                lo, hi = tp.parse_iso(q["timeMin"][0]), tp.parse_iso(q["timeMax"][0])
                items = [e for e in store.values()
                         if tp.parse_iso(e["start"]["dateTime"]) < hi and tp.parse_iso(e["end"]["dateTime"]) > lo]
                return httpx.Response(200, json={"items": items})
            if req.method == "GET":
                return httpx.Response(200, json=store[eid]) if eid in store else httpx.Response(404, json={})
            self.writes.append((req.method, path))
            if req.method == "POST":
                body = json.loads(req.content)
                nid = f"new{len(store)}"
                store[nid] = {"id": nid, "status": "confirmed", "htmlLink": f"https://cal/{nid}", **body}
                return httpx.Response(200, json=store[nid])
            if req.method == "PATCH":
                store[eid].update(json.loads(req.content))
                return httpx.Response(200, json=store[eid])
            if req.method == "DELETE":
                store.pop(eid, None)
                return httpx.Response(204)
        return httpx.Response(404, json={"error": {"message": f"unexpected {url}"}})


@pytest.fixture()
def g(tmp_path, monkeypatch):
    monkeypatch.setenv("TANAYOS_SECRETS_FILE", "1")
    monkeypatch.setenv("TANAYOS_DATA_DIR", str(tmp_path / "gdata"))
    monkeypatch.setattr(tp, "now", lambda: FIXED)
    fake = FakeGoogle()
    auth.set_transport(httpx.MockTransport(fake.handler))
    auth._pending.clear()
    cal.reset()
    google._snapshot.update(events=[], at=None)
    yield fake
    auth.set_transport(None)
    cal.reset()


def connect(fake: FakeGoogle, code: str = "code-1") -> dict:
    auth.set_client(CLIENT_ID, "secret-xyz-123")
    info = auth.auth_url("gmail,calendar")
    return asyncio.run(auth.exchange(code, info["state"]))


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ OAuth

def test_connect_flow_over_http(client, g, tmp_path):
    r = client.get("/api/integrations/google/connect?scopes=gmail,calendar")
    assert r.status_code == 409  # no client yet
    assert client.put("/api/integrations/google/client",
                      json={"client_id": "nope", "client_secret": "x" * 10}).status_code == 422
    r = client.put("/api/integrations/google/client", json={"client_id": CLIENT_ID, "client_secret": "secret-xyz-123"})
    assert r.status_code == 200 and r.json()["client_configured"]
    r = client.get("/api/integrations/google/connect?scopes=gmail,calendar")
    assert r.status_code == 200
    q = parse_qs(urlparse(r.json()["url"]).query)
    assert q["redirect_uri"] == ["http://127.0.0.1:4200/api/integrations/google/callback"]
    assert q["access_type"] == ["offline"] and q["prompt"] == ["consent"]
    assert q["include_granted_scopes"] == ["true"] and q["code_challenge_method"] == ["S256"]
    assert auth.CALENDAR in q["scope"][0] and auth.GMAIL_READONLY in q["scope"][0] and "openid" in q["scope"][0]
    state = q["state"][0]

    r = client.get(f"/api/integrations/google/callback?code=code-1&state={state}")
    assert r.status_code == 200 and "Connected — you can close this tab" in r.text and "me@gmail.com" in r.text
    # replaying the state fails
    assert client.get(f"/api/integrations/google/callback?code=code-1&state={state}").status_code == 400

    accts = client.get("/api/integrations/google/accounts").json()
    assert [a["email"] for a in accts] == ["me@gmail.com"]
    assert accts[0]["services"] == ["calendar", "gmail"]
    raw = (tmp_path / "gdata" / "google_accounts.json").read_text()
    assert "rt-" not in raw and "secret" not in raw and "at:" not in raw  # no secrets in data/
    assert secrets_store.get_secret("google:me@gmail.com") == "rt-me@gmail.com"

    r = client.post("/api/integrations/google/accounts/me@gmail.com/disconnect")
    assert r.json() == {"disconnected": "me@gmail.com", "revoked": True}
    assert secrets_store.get_secret("google:me@gmail.com") is None
    assert client.get("/api/integrations/google/accounts").json() == []
    assert client.post("/api/integrations/google/accounts/me@gmail.com/disconnect").status_code == 404


def test_callback_error_and_unknown_scope(client, g):
    assert client.get("/api/integrations/google/callback?error=access_denied").status_code == 400
    auth.set_client(CLIENT_ID, "secret-xyz-123")
    assert client.get("/api/integrations/google/connect?scopes=drive").status_code == 422


def test_access_token_cache_refresh_and_expiry(g, monkeypatch):
    connect(g)
    connect(g, "code-2")
    assert sorted(a["email"] for a in auth.accounts()) == ["me@gmail.com", "work@purdue.edu"]
    t1 = run(auth.access_token("me@gmail.com", auth.CALENDAR))
    n = len(g.calls)
    assert run(auth.access_token("ME@gmail.com", "calendar")) == t1 and len(g.calls) == n  # cached
    auth._cache["me@gmail.com"]["exp"] = 0  # expired -> refresh
    t2 = run(auth.access_token("me@gmail.com", auth.GMAIL_READONLY))
    assert t2 != t1 and g.calls[-1] == ("POST", auth.TOKEN_URL)
    with pytest.raises(auth.GoogleAuthError):
        run(auth.access_token("nobody@gmail.com", auth.CALENDAR))
    # Google expired the refresh token (Testing-mode apps: 7 days)
    g.refresh_ok = False
    auth.reset_cache()
    with pytest.raises(auth.GoogleAuthError, match="reconnect"):
        run(auth.access_token("me@gmail.com", auth.CALENDAR))
    acct = next(a for a in auth.accounts() if a["email"] == "me@gmail.com")
    assert acct["needs_reconnect"] is True
    checks = run(google.doctor(None))
    bad = [c for c in checks if c["name"] == "Google token · me@gmail.com"][0]
    assert bad["ok"] is False and "fix" in bad


def test_scope_not_granted(g):
    connect(g)
    accts = auth._read_accounts()
    accts["me@gmail.com"]["scopes"] = [auth.GMAIL_READONLY]
    auth._write_accounts(accts)
    with pytest.raises(auth.GoogleAuthError, match="calendar"):
        run(auth.access_token("me@gmail.com", auth.CALENDAR))
    assert auth.accounts_with("gmail") == ["me@gmail.com"] and auth.accounts_with(auth.CALENDAR) == []


def test_doctor_without_client(g):
    checks = run(google.doctor(None))
    assert checks[0]["ok"] is False and "fix" in checks[0]
    connect(g)
    checks = run(google.doctor(None))
    assert all(c["ok"] for c in checks), checks


# ------------------------------------------------------------------ time parsing

def test_timeparse():
    ref = FIXED  # Wed Oct 7
    assert tp.parse_day_range("what do I have tomorrow", ref).start == date(2026, 10, 8)
    assert tp.parse_day_range("on friday", ref).start == date(2026, 10, 9)
    assert tp.parse_day_range("wednesday", ref).start == date(2026, 10, 7)
    assert tp.parse_day_range("next wednesday", ref).start == date(2026, 10, 14)
    wk = tp.parse_day_range("what's my week look like", ref)
    assert (wk.start, wk.days) == (date(2026, 10, 7), 7)
    nw = tp.parse_day_range("next week", ref)
    assert nw.start == date(2026, 10, 12) and nw.days == 7
    assert tp.parse_day_range("oct 20", ref).start == date(2026, 10, 20)
    assert tp.parse_day_range("10/3", ref).start == date(2027, 10, 3)  # past -> next year
    assert tp.parse_day_range("how are you", ref) is None
    a, b = tp.parse_time_range("block 3-5pm")
    assert (a.hour, b.hour) == (15, 17)
    a, b = tp.parse_time_range("from 9am to 11:30")
    assert (a.hour, b.hour, b.minute) == (9, 11, 30)
    assert tp.parse_time_range("2 to 3 hours") is None
    assert tp.parse_duration("find 2 hours") == 120
    assert tp.parse_duration("an hour and a half") == 90
    assert tp.parse_duration("45 min") == 45
    assert tp.parse_duration("meeting at 10:30 am") is None
    times = tp.find_times("move my 3pm to 5")
    assert [(t.hour, t.explicit) for t, _, _ in times] == [(15, True), (5, False)]
    assert tp.near(times[1][0], 15).hour == 17
    assert tp.near(tp.ClockTime(10, 0, False), 21).hour == 22
    assert tp.find_times("find 2 hours") == []
    assert tp.fmt_range(L(7, 15), L(7, 17)) == "3–5 PM"
    assert tp.fmt_range(L(7, 11, 30), L(7, 13)) == "11:30 AM–1 PM"


def test_find_slots_respects_events_and_hours():
    busy = cal.busy_intervals([
        {"start": L(8, 9).isoformat(), "end": L(8, 10, 30).isoformat(), "busy": True},
        {"start": L(8, 10).isoformat(), "end": L(8, 12).isoformat(), "busy": True},  # overlaps -> merged
        {"start": L(8, 13).isoformat(), "end": L(8, 14).isoformat(), "busy": True},
        {"start": L(8, 14).isoformat(), "end": L(8, 20).isoformat(), "busy": False},  # transparent/declined
    ])
    assert busy == [(L(8, 9), L(8, 12)), (L(8, 13), L(8, 14))]
    slots = cal.find_slots(busy, minutes=120, start=L(8, 0), end=L(9, 0), work_start=9, work_end=22)
    assert slots == [(L(8, 14), L(8, 16)), (L(8, 16), L(8, 18))]  # 12-13 too short; big block offers 2 starts
    slots = cal.find_slots(busy, minutes=60, start=L(8, 0), end=L(9, 0), work_start=9, work_end=22)
    assert slots[0] == (L(8, 12), L(8, 13))
    # the past is never offered; rounded up to 15 min
    slots = cal.find_slots([], minutes=60, start=L(7, 0), end=L(8, 0), now=L(7, 10, 5))
    assert slots[0][0] == L(7, 10, 15)
    # working hours end
    assert cal.find_slots([], minutes=60, start=L(7, 0), end=L(8, 0), now=L(7, 21, 30)) == []
    free = cal.free_blocks(busy, L(8, 0), L(9, 0), work_start=9, work_end=18)
    assert free == [(L(8, 12), L(8, 13)), (L(8, 14), L(8, 18))]


# ------------------------------------------------------------------ calendar REST

def _seed(fake: FakeGoogle) -> None:
    fake.add("me@gmail.com", "e1", "Standup", L(7, 15), L(7, 16))
    fake.add("me@gmail.com", "e2", "Gym", L(8, 9), L(8, 10))
    fake.add("work@purdue.edu", "w1", "CS 373 lecture", L(8, 10, 30), L(8, 11, 45))
    fake.add("work@purdue.edu", "w2", "Office hours", L(8, 13), L(8, 14), transparency="transparent")


def test_events_and_freebusy_endpoints(client, g):
    connect(g)
    connect(g, "code-2")
    _seed(g)
    r = client.get("/api/integrations/google/calendar/calendars").json()
    assert {c["summary"] for c in r["calendars"]} == {"me@gmail.com", "Holidays", "work@purdue.edu"}
    hol = next(c for c in r["calendars"] if c["summary"] == "Holidays")
    assert hol["writable"] is False
    r = client.get("/api/integrations/google/calendar/events",
                   params={"start": "2026-10-07", "end": "2026-10-09"}).json()
    titles = [e["title"] for e in r["events"]]
    assert titles == ["Standup", "Gym", "CS 373 lecture", "Office hours"]
    oh = r["events"][-1]
    assert oh["busy"] is False and oh["account"] == "work@purdue.edu"
    fb = client.get("/api/integrations/google/calendar/freebusy",
                    params={"start": "2026-10-08", "end": "2026-10-09"}).json()
    assert len(fb["busy"]) == 2
    r = client.post("/api/integrations/google/calendar/find-time",
                    json={"duration_minutes": 120, "start": "2026-10-08", "end": "2026-10-09"}).json()
    assert r["slots"][0]["start"] == L(8, 11, 45).isoformat()
    assert client.get("/api/integrations/google/calendar/events",
                      params={"start": "2026-10-09", "end": "2026-10-08"}).status_code == 422
    s = client.put("/api/integrations/google/calendar/settings", json={"work_start": 8, "work_end": 20}).json()
    assert s["work_start"] == 8 and s["work_end"] == 20
    assert client.put("/api/integrations/google/calendar/settings", json={"work_start": 20, "work_end": 8}).status_code == 422


def test_proposals_never_write_without_confirm(client, g):
    connect(g)
    _seed(g)
    body = {"action": "create", "event": {"title": "Deep work", "start": L(8, 14).isoformat(), "end": L(8, 16).isoformat()}}
    p = client.post("/api/integrations/google/calendar/proposals", json=body).json()
    assert p["status"] == "pending" and "Deep work" in p["preview"] and p["id"].startswith("cal_")
    assert g.writes == []
    assert [x["id"] for x in client.get("/api/integrations/google/calendar/proposals").json()] == [p["id"]]
    done = client.post(f"/api/integrations/google/calendar/proposals/{p['id']}/confirm").json()
    assert done["status"] == "done" and done["result"]["html_link"]
    assert g.writes == [("POST", "/calendars/primary/events")]
    # idempotent
    client.post(f"/api/integrations/google/calendar/proposals/{p['id']}/confirm")
    assert len(g.writes) == 1

    up = client.post("/api/integrations/google/calendar/proposals", json={
        "action": "update", "calendar_id": "primary", "event_id": "e1", "event": {"start": L(7, 17).isoformat()}}).json()
    assert "Standup" in up["preview"] and "5–6 PM" in up["preview"]
    assert len(g.writes) == 1
    client.post(f"/api/integrations/google/calendar/proposals/{up['id']}/confirm")
    assert g.events["me@gmail.com"]["e1"]["end"]["dateTime"] == L(7, 18).isoformat()

    de = client.post("/api/integrations/google/calendar/proposals", json={
        "action": "delete", "calendar_id": "primary", "event_id": "e2"}).json()
    client.post(f"/api/integrations/google/calendar/proposals/{de['id']}/cancel")
    assert client.post(f"/api/integrations/google/calendar/proposals/{de['id']}/confirm").status_code == 409
    assert "e2" in g.events["me@gmail.com"]
    assert client.post("/api/integrations/google/calendar/proposals/nope/confirm").status_code == 404
    bad = client.post("/api/integrations/google/calendar/proposals", json={
        "action": "create", "event": {"title": "x", "start": L(8, 16).isoformat(), "end": L(8, 15).isoformat()}})
    assert bad.status_code == 422


def test_proposal_requires_calendar_account(client, g):
    r = client.post("/api/integrations/google/calendar/proposals", json={"action": "create", "event": {"title": "x"}})
    assert r.status_code == 409


# ------------------------------------------------------------------ chat

class _Orch:
    answerer = None


def chat(text: str):
    return run(gchat.handle_chat(_Orch(), ChatRequest(message=text, conversation_id="chat-general"), None))


def test_chat_classify_declines_other_things():
    for text in ["what is due tomorrow", "remind me to call mom at 5", "add milk to todoist", "any important emails?",
                 "fix the calendar view in tanayos", "what is the capital of france", "/start pantheon fix x"]:
        assert gchat.classify(text) is None, text
    assert gchat.classify("what's my week look like") == "agenda"
    assert gchat.classify("find 2 hours for pantheon tomorrow") == "find"
    assert gchat.classify("move my 3pm to 5") == "move"
    assert gchat.classify("block time for gym friday") == "block"
    assert gchat.classify("/calendar-confirm cal_x") == "confirm"


def test_chat_not_connected(g):
    r = chat("what's on my calendar tomorrow")
    assert "isn't connected" in r.content


def test_chat_reads(g):
    connect(g)
    connect(g, "code-2")
    _seed(g)
    r = chat("what do I have tomorrow")
    assert "Gym" in r.content and "CS 373 lecture" in r.content and r.suggested_command is None
    r = chat("what's my week look like")
    assert "Standup" in r.content and "**Tomorrow**" in r.content and "**Fri Oct 9** — free" in r.content
    r = chat("am I free at 9:30 tomorrow")
    assert r.content.startswith("No") and "Gym" in r.content
    r = chat("am I free at 4 tomorrow")
    assert r.content.startswith("Yes")
    r = chat("what's next")
    assert "Standup" in r.content


def test_chat_find_and_confirm(g):
    connect(g)
    _seed(g)
    r = chat("find 2 hours for pantheon tomorrow")
    assert r.suggested_command and r.suggested_command.startswith("/calendar-confirm cal_")
    assert r.suggested_label.startswith("Confirm: Pantheon")
    assert "10 AM–12 PM" in r.content  # after Gym (9-10); the work account isn't connected here
    assert g.writes == []
    pid = r.suggested_command.split()[-1]
    done = chat(f"/calendar-confirm {pid}")
    assert done.content.startswith("Added") and g.writes == [("POST", "/calendars/primary/events")]
    created = [e for e in g.events["me@gmail.com"].values() if e.get("summary") == "Pantheon"][0]
    assert tp.parse_iso(created["start"]["dateTime"]) == L(8, 10)


def test_chat_block_move_delete(g):
    connect(g)
    _seed(g)
    r = chat("block 3-5pm tomorrow for studying")
    assert "Studying" in r.content and "3–5 PM" in r.content and r.suggested_command
    r = chat("move my 3pm to 5")
    assert "Standup" in r.content and "5–6 PM" in r.content and r.suggested_label.startswith("Confirm: Move Standup")
    pid = r.suggested_command.split()[-1]
    assert chat(f"/calendar-confirm {pid}").content.startswith("Updated")
    assert g.events["me@gmail.com"]["e1"]["start"]["dateTime"] == L(7, 17).isoformat()
    r = chat("cancel my gym tomorrow")
    assert "Delete" in r.content and "Gym" in r.content
    pid = r.suggested_command.split()[-1]
    assert chat(f"/calendar-cancel {pid}").content.startswith("Dropped")
    assert "e2" in g.events["me@gmail.com"]
    r = chat("push my standup back an hour")
    assert "6–7 PM" in r.content and r.suggested_command  # standup is at 5 now
    r = chat("move my 7am to 8")
    assert "don't see" in r.content
    assert g.writes == [("PATCH", "/calendars/primary/events/e1")]


def test_chat_through_api(client, g):
    connect(g)
    _seed(g)
    r = client.post("/api/chat", json={"message": "what's on my calendar tomorrow", "conversation_id": "chat-general"})
    assert r.status_code == 200 and "Gym" in r.json()["content"]


def test_briefing_and_context(g):
    assert run(google.briefing(None)) is None
    connect(g)
    _seed(g)
    sec = run(google.briefing(None))
    assert sec["title"] == "Today's calendar" and any("Standup" in x for x in sec["lines"])
    run(google._refresh_snapshot())
    assert "Standup" in google.context(None, message="what should I do today")
    assert google.context(None, message="explain recursion") == ""
