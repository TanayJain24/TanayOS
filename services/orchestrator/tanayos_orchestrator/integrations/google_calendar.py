"""Google Calendar over plain REST (httpx), across every connected account with the calendar scope.

Reads: calendars, events (single, expanded instances), free/busy from those events, slot finder.
Writes (create / update / delete) ONLY through proposals: `propose(...)` stores a pending proposal with a human
preview (data/google_proposals.json); nothing touches Google until `confirm(id)`.
Settings (data/google_calendar.json): working hours (default 9–22), default account/calendar, hidden calendars."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import google_auth as auth
from . import google_timeparse as tp

log = logging.getLogger("tanayos.google.calendar")

API = "https://www.googleapis.com/calendar/v3"
CAL_TTL_S = 300
EVENTS_TTL_S = 60
PROPOSAL_TTL_S = 24 * 3600
WRITABLE = ("owner", "writer")

DEFAULT_SETTINGS: dict[str, Any] = {
    "work_start": 9.0,  # hours (local), e.g. 9.5 = 9:30
    "work_end": 22.0,
    "default_account": None,
    "default_calendar": "primary",
    "hidden_calendars": [],  # "<email>|<calendar id>"
}


class CalendarError(RuntimeError):
    pass


def _data_dir() -> Path:
    return auth._data_dir()


# ------------------------------------------------------------------ settings

def get_settings() -> dict[str, Any]:
    out = dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads((_data_dir() / "google_calendar.json").read_text())
        if isinstance(raw, dict):
            out.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return out


def save_settings(patch: dict[str, Any]) -> dict[str, Any]:
    cur = get_settings()
    for k, v in patch.items():
        if k not in DEFAULT_SETTINGS or v is None and k in ("work_start", "work_end"):
            continue
        cur[k] = v
    ws, we = float(cur["work_start"]), float(cur["work_end"])
    if not (0 <= ws < we <= 24):
        raise ValueError("working hours must satisfy 0 ≤ start < end ≤ 24")
    cur["work_start"], cur["work_end"] = ws, we
    f = _data_dir() / "google_calendar.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cur, indent=1))
    invalidate()
    return cur


def calendar_accounts() -> list[str]:
    return auth.accounts_with(auth.CALENDAR)


# ------------------------------------------------------------------ HTTP

async def _api(email: str, method: str, path: str, *, params: dict | None = None, body: dict | None = None,
               retry: bool = True) -> Any:
    token = await auth.access_token(email, auth.CALENDAR)
    try:
        async with auth.http_client() as c:
            r = await c.request(method, API + path, params=params, json=body,
                                headers={"Authorization": f"Bearer {token}"})
    except Exception as exc:
        raise CalendarError(f"Couldn't reach Google Calendar for {email}: {exc!r}") from exc
    if r.status_code == 401 and retry:
        auth._cache.pop(email.lower(), None)
        return await _api(email, method, path, params=params, body=body, retry=False)
    if r.status_code in (204, 410) and method == "DELETE":
        return None
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message") or r.text[:200]
        except ValueError:
            msg = r.text[:200]
        raise CalendarError(f"Google Calendar {r.status_code} for {email}: {msg}")
    return r.json() if r.content else None


# ------------------------------------------------------------------ calendars

_cal_cache: dict[str, tuple[float, list[dict]]] = {}
_ev_cache: dict[tuple, tuple[float, dict]] = {}


def invalidate() -> None:
    _ev_cache.clear()


def reset() -> None:
    _cal_cache.clear()
    _ev_cache.clear()


def _cal_key(email: str, cal_id: str) -> str:
    return f"{email}|{cal_id}"


async def _account_calendars(email: str, refresh: bool = False) -> list[dict]:
    hit = _cal_cache.get(email)
    if hit and not refresh and time.time() - hit[0] < CAL_TTL_S:
        return hit[1]
    items: list[dict] = []
    token = None
    for _ in range(5):
        params = {"maxResults": 250, **({"pageToken": token} if token else {})}
        data = await _api(email, "GET", "/users/me/calendarList", params=params) or {}
        items += data.get("items", [])
        token = data.get("nextPageToken")
        if not token:
            break
    hidden = set(get_settings()["hidden_calendars"])
    cals = []
    for it in items:
        if it.get("deleted"):
            continue
        key = _cal_key(email, it["id"])
        primary = bool(it.get("primary"))
        cals.append({
            "key": key,
            "id": "primary" if primary else it["id"],
            "raw_id": it["id"],
            "account": email,
            "summary": it.get("summaryOverride") or it.get("summary") or it["id"],
            "color": it.get("backgroundColor") or "#7c9cff",
            "foreground": it.get("foregroundColor") or "#000000",
            "primary": primary,
            "access_role": it.get("accessRole", "reader"),
            "writable": it.get("accessRole") in WRITABLE,
            "selected": bool(it.get("selected")) or primary,
            "hidden": key in hidden or _cal_key(email, "primary" if primary else it["id"]) in hidden,
            "time_zone": it.get("timeZone"),
        })
    cals.sort(key=lambda c: (not c["primary"], c["summary"].lower()))
    _cal_cache[email] = (time.time(), cals)
    return cals


async def list_calendars(refresh: bool = False) -> dict:
    out: list[dict] = []
    errors: list[dict] = []
    results = await asyncio.gather(*(_account_calendars(e, refresh) for e in calendar_accounts()),
                                   return_exceptions=True)
    for email, res in zip(calendar_accounts(), results, strict=False):
        if isinstance(res, BaseException):
            errors.append({"account": email, "error": str(res)})
        else:
            out += res
    return {"calendars": out, "errors": errors}


def visible(cal: dict) -> bool:
    return cal["selected"] and not cal["hidden"]


# ------------------------------------------------------------------ events

def _when(obj: dict) -> tuple[datetime, bool]:
    if obj.get("dateTime"):
        return tp.parse_iso(obj["dateTime"]), False
    return tp.at(date.fromisoformat(obj["date"])), True


def normalize_event(raw: dict, cal: dict) -> dict | None:
    if raw.get("status") == "cancelled" or "start" not in raw:
        return None
    start, all_day = _when(raw["start"])
    end, _ = _when(raw.get("end") or raw["start"])
    if end <= start:
        end = start + (timedelta(days=1) if all_day else timedelta(minutes=30))
    response = None
    for a in raw.get("attendees") or []:
        if a.get("self"):
            response = a.get("responseStatus")
    busy = not all_day and raw.get("transparency") != "transparent" and response != "declined"
    conf = raw.get("conferenceData") or {}
    meet = raw.get("hangoutLink") or next((e.get("uri") for e in conf.get("entryPoints") or []
                                           if e.get("entryPointType") == "video"), None)
    return {
        "id": raw["id"],
        "key": f"{cal['account']}|{cal['id']}|{raw['id']}",
        "ical_uid": raw.get("iCalUID"),
        "calendar_id": cal["id"],
        "calendar_key": cal["key"],
        "calendar": cal["summary"],
        "account": cal["account"],
        "color": cal["color"],
        "writable": cal["writable"],
        "title": raw.get("summary") or "(no title)",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "all_day": all_day,
        "location": raw.get("location"),
        "description": (raw.get("description") or "")[:1000] or None,
        "html_link": raw.get("htmlLink"),
        "meet_link": meet,
        "busy": busy,
        "response": response,
        "attendees": len(raw.get("attendees") or []),
        "recurring": bool(raw.get("recurringEventId")),
    }


async def _calendar_events(cal: dict, start: datetime, end: datetime) -> list[dict]:
    out: list[dict] = []
    token = None
    for _ in range(4):
        params = {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                  "orderBy": "startTime", "maxResults": 250, **({"pageToken": token} if token else {})}
        data = await _api(cal["account"], "GET", f"/calendars/{quote(cal['raw_id'], safe='')}/events",
                          params=params) or {}
        for raw in data.get("items", []):
            ev = normalize_event(raw, cal)
            if ev:
                out.append(ev)
        token = data.get("nextPageToken")
        if not token:
            break
    return out


async def list_events(start: datetime, end: datetime, *, calendars: list[str] | None = None,
                      refresh: bool = False) -> dict:
    """Events overlapping [start, end) on every visible calendar (or exactly `calendars` keys)."""
    ck = (start.isoformat(), end.isoformat(), tuple(sorted(calendars or [])))
    hit = _ev_cache.get(ck)
    if hit and not refresh and time.time() - hit[0] < EVENTS_TTL_S:
        return hit[1]
    cl = await list_calendars()
    cals = [c for c in cl["calendars"] if (c["key"] in calendars if calendars else visible(c))]
    errors = list(cl["errors"])
    results = await asyncio.gather(*(_calendar_events(c, start, end) for c in cals), return_exceptions=True)
    events: list[dict] = []
    seen: dict[tuple, int] = {}
    for cal, res in zip(cals, results, strict=False):
        if isinstance(res, BaseException):
            errors.append({"account": cal["account"], "calendar": cal["summary"], "error": str(res)})
            continue
        for ev in res:
            dk = (ev["ical_uid"] or ev["key"], ev["start"])
            if dk in seen:  # same meeting on two of your calendars: keep the writable copy
                if ev["writable"] and not events[seen[dk]]["writable"]:
                    events[seen[dk]] = ev
                continue
            seen[dk] = len(events)
            events.append(ev)
    events.sort(key=lambda e: (e["start"], not e["all_day"], e["title"]))
    out = {"events": events, "calendars": cl["calendars"], "errors": errors,
           "start": start.isoformat(), "end": end.isoformat()}
    _ev_cache[ck] = (time.time(), out)
    return out


async def day_events(d: date, days: int = 1) -> dict:
    return await list_events(tp.at(d), tp.at(d + timedelta(days=days)))


# ------------------------------------------------------------------ free / busy + slots

Interval = tuple[datetime, datetime]


def busy_intervals(events: list[dict]) -> list[Interval]:
    iv = sorted((tp.parse_iso(e["start"]), tp.parse_iso(e["end"])) for e in events if e.get("busy"))
    merged: list[list[datetime]] = []
    for s, e in iv:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def _hm(hours: float) -> tuple[int, int]:
    h = int(hours)
    return h, int(round((hours - h) * 60))


def _ceil(dt: datetime, step: int) -> datetime:
    dt = dt.replace(second=0, microsecond=0) + (timedelta(minutes=1) if dt.second or dt.microsecond else timedelta())
    extra = (-dt.minute) % step
    return dt + timedelta(minutes=extra)


def free_blocks(busy: list[Interval], start: datetime, end: datetime, *, work_start: float = 9,
                work_end: float = 22, now: datetime | None = None, step: int = 15) -> list[Interval]:
    """Free time inside working hours between start and end (minus busy, minus the past)."""
    out: list[Interval] = []
    d = tp.to_local(start).date()
    last = tp.to_local(end - timedelta(microseconds=1)).date()
    floor = _ceil(now, step) if now else None
    while d <= last:
        ws, we = tp.at(d, *_hm(work_start)), tp.at(d, *_hm(work_end)) if work_end < 24 else tp.at(d + timedelta(days=1))
        lo, hi = max(ws, start), min(we, end)
        if floor:
            lo = max(lo, floor)
        cur = lo
        for bs, be in busy:
            if be <= cur or bs >= hi:
                continue
            if bs > cur:
                out.append((cur, bs))
            cur = max(cur, be)
        if cur < hi:
            out.append((cur, hi))
        d += timedelta(days=1)
    return [(s, e) for s, e in out if e - s >= timedelta(minutes=step)]


def find_slots(busy: list[Interval], *, minutes: int, start: datetime, end: datetime, work_start: float = 9,
               work_end: float = 22, now: datetime | None = None, step: int = 15, max_slots: int = 5) -> list[Interval]:
    """Up to `max_slots` options of `minutes` length: the earliest start in each free block that fits."""
    need = timedelta(minutes=minutes)
    gap = max(need, timedelta(hours=1))
    firsts: list[Interval] = []
    extras: list[Interval] = []
    for fs, fe in free_blocks(busy, start, end, work_start=work_start, work_end=work_end, now=now, step=step):
        s = _ceil(fs, step)
        if fe - s < need:
            continue
        firsts.append((s, s + need))
        s2 = s + gap  # a big free block offers a second, later start too
        if fe - s2 >= need:
            extras.append((s2, s2 + need))
    chosen = firsts[:max_slots]
    for x in extras:
        if len(chosen) >= max_slots:
            break
        chosen.append(x)
    return sorted(chosen)


# ------------------------------------------------------------------ proposals (two-step writes)

def _proposals_file() -> Path:
    return _data_dir() / "google_proposals.json"


def _load_proposals() -> dict[str, dict]:
    try:
        raw = json.loads(_proposals_file().read_text())
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_proposals(items: dict[str, dict]) -> None:
    cutoff = time.time() - 7 * 24 * 3600
    items = {k: v for k, v in items.items() if v.get("created_ts", 0) > cutoff}
    f = _proposals_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, indent=1))
    os.replace(tmp, f)


def get_proposal(pid: str) -> dict | None:
    p = _load_proposals().get(pid)
    if p and p["status"] == "pending" and time.time() - p["created_ts"] > PROPOSAL_TTL_S:
        p["status"] = "expired"
    return p


def list_proposals(status: str | None = "pending") -> list[dict]:
    out = []
    for pid in list(_load_proposals()):
        p = get_proposal(pid)
        if p and (status is None or p["status"] == status):
            out.append(p)
    return sorted(out, key=lambda p: p["created_ts"], reverse=True)


def _resolve_account(account: str | None) -> str:
    accts = calendar_accounts()
    if not accts:
        raise CalendarError("No Google account with Calendar access is connected.")
    if account:
        account = account.lower()
        if account not in accts:
            raise CalendarError(f"{account} isn't connected with Calendar access.")
        return account
    default = get_settings().get("default_account")
    return default if default in accts else accts[0]


def _time_obj(value: str, all_day: bool) -> dict:
    if all_day:
        return {"date": value[:10]}
    return {"dateTime": tp.parse_iso(value).isoformat()}


def _event_body(ev: dict, *, partial: bool = False) -> dict:
    body: dict[str, Any] = {}
    if "title" in ev and ev["title"] is not None:
        body["summary"] = ev["title"]
    for k in ("description", "location"):
        if ev.get(k) is not None:
            body[k] = ev[k]
    all_day = bool(ev.get("all_day"))
    if ev.get("start"):
        body["start"] = _time_obj(ev["start"], all_day)
    if ev.get("end"):
        body["end"] = _time_obj(ev["end"], all_day)
    if not partial and ("summary" not in body or "start" not in body or "end" not in body):
        raise CalendarError("A new event needs a title, start and end.")
    return body


def _when_text(start: str, end: str, all_day: bool = False) -> str:
    s, e = tp.parse_iso(start), tp.parse_iso(end)
    if all_day:
        last = (e - timedelta(days=1)).date()
        return tp.fmt_day(s.date()) + ("" if last <= s.date() else f" – {tp.fmt_day(last)}") + " (all day)"
    return f"{tp.fmt_day(s.date())} {tp.fmt_range(s, e)}"


async def propose(action: str, *, account: str | None = None, calendar_id: str | None = None,
                  event_id: str | None = None, event: dict | None = None, source: str = "api") -> dict:
    """Store a pending create/update/delete with a human preview. Nothing is written to Google here."""
    if action not in ("create", "update", "delete"):
        raise CalendarError("action must be create, update or delete")
    email = _resolve_account(account)
    cal_id = calendar_id or get_settings().get("default_calendar") or "primary"
    event = {k: v for k, v in (event or {}).items() if v is not None}
    before = None
    if action == "create":
        body = _event_body(event)
        if not event.get("all_day") and tp.parse_iso(event["end"]) <= tp.parse_iso(event["start"]):
            raise CalendarError("The event must end after it starts.")
        when = _when_text(event["start"], event["end"], bool(event.get("all_day")))
        summary = f"{event['title']} · {when}"
        preview = f"**Create** “{event['title']}” — {when}"
        if event.get("location"):
            preview += f" @ {event['location']}"
    else:
        if not event_id:
            raise CalendarError("event_id is required to update or delete")
        cals = {c["id"]: c for c in await _account_calendars(email)}
        cal = cals.get(cal_id) or next((c for c in cals.values() if c["raw_id"] == cal_id), None)
        if cal is None:
            raise CalendarError(f"Calendar {cal_id} not found for {email}.")
        if not cal["writable"]:
            raise CalendarError(f"“{cal['summary']}” is read-only for you ({cal['access_role']}).")
        raw = await _api(email, "GET", f"/calendars/{quote(cal['raw_id'], safe='')}/events/{quote(event_id, safe='')}")
        before = normalize_event(raw or {}, cal)
        if before is None:
            raise CalendarError("That event no longer exists.")
        cal_id = cal["id"]
        old_when = _when_text(before["start"], before["end"], before["all_day"])
        if action == "delete":
            summary = f"Delete {before['title']}"
            preview = f"**Delete** “{before['title']}” — {old_when}"
            if before["recurring"]:
                preview += " (only this occurrence)"
        else:
            body = _event_body(event, partial=True)
            if not body:
                raise CalendarError("Nothing to change.")
            if "start" in event and "end" not in event and not before["all_day"]:  # keep the duration
                dur = tp.parse_iso(before["end"]) - tp.parse_iso(before["start"])
                event["end"] = (tp.parse_iso(event["start"]) + dur).isoformat()
            new_start, new_end = event.get("start", before["start"]), event.get("end", before["end"])
            if tp.parse_iso(new_end) <= tp.parse_iso(new_start):
                raise CalendarError("The event must end after it starts.")
            new_when = _when_text(new_start, new_end, bool(event.get("all_day", before["all_day"])))
            title = event.get("title") or before["title"]
            changes = []
            if new_when != old_when:
                changes.append(f"{old_when} → **{new_when}**")
            if event.get("title") and event["title"] != before["title"]:
                changes.append(f"rename to “{event['title']}”")
            for k in ("location", "description"):
                if k in event and event[k] != before.get(k):
                    changes.append(f"{k}: {event[k] or '(cleared)'}")
            preview = f"**Update** “{before['title']}” — " + ("; ".join(changes) or "no visible change")
            summary = f"Move {title} → {new_when}" if new_when != old_when else f"Update {title}"
    pid = "cal_" + secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")
    p = {
        "id": pid,
        "action": action,
        "account": email,
        "calendar_id": cal_id,
        "event_id": event_id,
        "event": event,
        "before": before,
        "preview": preview,
        "summary": summary,
        "source": source,
        "status": "pending",
        "created_ts": time.time(),
        "created_at": tp.now().isoformat(),
        "result": None,
        "error": None,
    }
    items = _load_proposals()
    items[pid] = p
    _save_proposals(items)
    return p


_confirm_lock = asyncio.Lock()


async def confirm(pid: str) -> dict:
    """Execute a pending proposal (the user's click). Idempotent: a done proposal is returned unchanged."""
    async with _confirm_lock:
        p = get_proposal(pid)
        if p is None:
            raise KeyError(pid)
        if p["status"] == "done":
            return p
        if p["status"] != "pending":
            raise CalendarError(f"This change is {p['status']} — ask again to get a fresh one.")
        email, cal_id = p["account"], p["calendar_id"]
        path = f"/calendars/{quote(cal_id, safe='')}/events"
        try:
            if p["action"] == "create":
                res = await _api(email, "POST", path, body=_event_body(p["event"]))
            elif p["action"] == "update":
                res = await _api(email, "PATCH", f"{path}/{quote(p['event_id'], safe='')}",
                                 body=_event_body(p["event"], partial=True))
            else:
                res = await _api(email, "DELETE", f"{path}/{quote(p['event_id'], safe='')}")
        except (CalendarError, auth.GoogleAuthError) as exc:
            p.update(status="failed", error=str(exc))
            _store(p)
            raise CalendarError(str(exc)) from exc
        p.update(status="done", error=None, done_at=tp.now().isoformat(),
                 result={"id": (res or {}).get("id") or p.get("event_id"), "html_link": (res or {}).get("htmlLink")})
        _store(p)
        invalidate()
        return p


def cancel(pid: str) -> dict:
    p = get_proposal(pid)
    if p is None:
        raise KeyError(pid)
    if p["status"] == "pending":
        p["status"] = "cancelled"
        _store(p)
    return p


def _store(p: dict) -> None:
    items = _load_proposals()
    items[p["id"]] = p
    _save_proposals(items)


# ------------------------------------------------------------------ formatting

def event_line(ev: dict, *, show_calendar: bool = True) -> str:
    if ev["all_day"]:
        when = "All day"
    else:
        when = tp.fmt_range(tp.parse_iso(ev["start"]), tp.parse_iso(ev["end"]))
    extra = []
    if ev.get("location"):
        extra.append(ev["location"][:60])
    if show_calendar and ev.get("calendar"):
        extra.append(ev["calendar"])
    tail = f" · _{' · '.join(extra)}_" if extra else ""
    declined = " ~~declined~~" if ev.get("response") == "declined" else ""
    return f"- **{when}** — {ev['title']}{declined}{tail}"


def agenda_markdown(events: list[dict], start: date, end: date, *, multi_calendar: bool = True) -> str:
    lines: list[str] = []
    d = start
    while d < end:
        lo, hi = tp.at(d), tp.at(d + timedelta(days=1))
        todays = [e for e in events if tp.parse_iso(e["start"]) < hi and tp.parse_iso(e["end"]) > lo]
        if (end - start).days > 1:
            lines.append(f"\n**{tp.fmt_day(d)}**" + ("" if todays else " — free"))
        lines += [event_line(e, show_calendar=multi_calendar) for e in todays]
        d += timedelta(days=1)
    return "\n".join(lines).strip()
