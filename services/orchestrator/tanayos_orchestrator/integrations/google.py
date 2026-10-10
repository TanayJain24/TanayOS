"""google integration (accounts + Calendar) — see integrations/__init__.py for the plug-in contract.

Auth endpoints live in google_auth.py (included below). Calendar logic: google_calendar.py; chat: google_chat.py.

REST (prefix /api/integrations/google):
  GET  /status                         {client_configured, client_id_hint, redirect_uri, accounts}
  PUT  /client {client_id, client_secret}   DELETE /client
  GET  /connect?scopes=gmail,calendar  {url, state}         GET /callback (Google redirects here)
  GET  /accounts                       POST /accounts/{email}/disconnect (also DELETE /accounts/{email})
  GET  /calendar/calendars             {calendars, errors}
  GET  /calendar/events?start&end[&calendars=key,key][&refresh=1]   {events, calendars, errors, start, end}
  GET  /calendar/freebusy?start&end    {busy: [{start,end}], free: [{start,end}], work_start, work_end}
  POST /calendar/find-time {duration_minutes, start?, end?, work_start?, work_end?}  {slots: [{start,end,label}]}
  GET/PUT /calendar/settings           {work_start, work_end, default_account, default_calendar, hidden_calendars}
  GET  /calendar/proposals             pending proposals
  POST /calendar/proposals {action, account?, calendar_id?, event_id?, event: {title,start,end,all_day?,location?,
                            description?}}  -> proposal {id, preview, summary, status: "pending", …}
  GET  /calendar/proposals/{id}        POST /calendar/proposals/{id}/confirm   POST /calendar/proposals/{id}/cancel
Nothing is ever written to Google without the confirm call.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import google_auth as auth
from . import google_calendar as cal
from . import google_chat
from . import google_timeparse as tp

log = logging.getLogger("tanayos.google")

router = APIRouter(prefix="/api/integrations/google", tags=["google"])
router.include_router(auth.router)


def _range(start: str | None, end: str | None, default_days: int = 7):
    try:
        s = tp.parse_iso(start) if start else tp.at(tp.now().date())
        e = tp.parse_iso(end) if end else s + timedelta(days=default_days)
    except ValueError as exc:
        raise HTTPException(422, f"bad start/end: {exc}") from exc
    if e <= s:
        raise HTTPException(422, "end must be after start")
    if e - s > timedelta(days=62):
        raise HTTPException(422, "range too long (max 62 days)")
    return s, e


def _no_calendar() -> None:
    if not cal.calendar_accounts():
        raise HTTPException(409, "No Google account with Calendar access is connected.")


@router.get("/calendar/calendars")
async def get_calendars(refresh: bool = False) -> dict:
    return await cal.list_calendars(refresh=refresh)


@router.get("/calendar/events")
async def get_events(start: str | None = None, end: str | None = None, calendars: str | None = None,
                     refresh: bool = False) -> dict:
    s, e = _range(start, end)
    keys = [k for k in (calendars or "").split(",") if k] or None
    return await cal.list_events(s, e, calendars=keys, refresh=refresh)


@router.get("/calendar/freebusy")
async def get_freebusy(start: str | None = None, end: str | None = None) -> dict:
    s, e = _range(start, end)
    st = cal.get_settings()
    data = await cal.list_events(s, e)
    busy = cal.busy_intervals(data["events"])
    free = cal.free_blocks(busy, s, e, work_start=st["work_start"], work_end=st["work_end"], now=tp.now())
    iso = lambda ivs: [{"start": a.isoformat(), "end": b.isoformat()} for a, b in ivs]  # noqa: E731
    return {"busy": iso(busy), "free": iso(free), "work_start": st["work_start"], "work_end": st["work_end"],
            "errors": data["errors"]}


class FindTimeBody(BaseModel):
    duration_minutes: int = 60
    start: str | None = None
    end: str | None = None
    work_start: float | None = None
    work_end: float | None = None
    max_slots: int = 6


@router.post("/calendar/find-time")
async def post_find_time(body: FindTimeBody) -> dict:
    if not 5 <= body.duration_minutes <= 16 * 60:
        raise HTTPException(422, "duration_minutes must be 5–960")
    s, e = _range(body.start, body.end)
    st = cal.get_settings()
    ws = body.work_start if body.work_start is not None else st["work_start"]
    we = body.work_end if body.work_end is not None else st["work_end"]
    data = await cal.list_events(s, e)
    slots = cal.find_slots(cal.busy_intervals(data["events"]), minutes=body.duration_minutes, start=s, end=e,
                           work_start=ws, work_end=we, now=tp.now(), max_slots=max(1, min(body.max_slots, 20)))
    return {"slots": [{"start": a.isoformat(), "end": b.isoformat(),
                       "label": f"{tp.fmt_day(a.date())} {tp.fmt_range(a, b)}"} for a, b in slots],
            "work_start": ws, "work_end": we, "errors": data["errors"]}


class SettingsBody(BaseModel):
    work_start: float | None = None
    work_end: float | None = None
    default_account: str | None = None
    default_calendar: str | None = None
    hidden_calendars: list[str] | None = None


@router.get("/calendar/settings")
async def get_cal_settings() -> dict:
    return cal.get_settings()


@router.put("/calendar/settings")
async def put_cal_settings(body: SettingsBody) -> dict:
    try:
        out = cal.save_settings(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cal.reset()
    return out


class EventFields(BaseModel):
    title: str | None = None
    start: str | None = None
    end: str | None = None
    all_day: bool | None = None
    location: str | None = None
    description: str | None = None


class ProposalBody(BaseModel):
    action: Literal["create", "update", "delete"]
    account: str | None = None
    calendar_id: str | None = None
    event_id: str | None = None
    event: EventFields | None = None


@router.get("/calendar/proposals")
async def get_proposals(status: str | None = "pending") -> list[dict]:
    return cal.list_proposals(None if status == "all" else status)


@router.post("/calendar/proposals")
async def post_proposal(body: ProposalBody) -> dict:
    _no_calendar()
    try:
        return await cal.propose(body.action, account=body.account, calendar_id=body.calendar_id,
                                 event_id=body.event_id,
                                 event=body.event.model_dump(exclude_none=True) if body.event else None)
    except (cal.CalendarError, auth.GoogleAuthError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/calendar/proposals/{pid}")
async def get_proposal(pid: str) -> dict:
    p = cal.get_proposal(pid)
    if p is None:
        raise HTTPException(404, "unknown proposal")
    return p


@router.post("/calendar/proposals/{pid}/confirm")
async def confirm_proposal(pid: str) -> dict:
    try:
        return await cal.confirm(pid)
    except KeyError as exc:
        raise HTTPException(404, "unknown proposal") from exc
    except (cal.CalendarError, auth.GoogleAuthError) as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/calendar/proposals/{pid}/cancel")
async def cancel_proposal(pid: str) -> dict:
    try:
        return cal.cancel(pid)
    except KeyError as exc:
        raise HTTPException(404, "unknown proposal") from exc


# ------------------------------------------------------------------ plug-in hooks

_snapshot: dict[str, Any] = {"events": [], "at": None}  # next ~36h, refreshed by start(); used by context()


async def _refresh_snapshot() -> None:
    now = tp.now()
    data = await cal.list_events(tp.at(now.date()), tp.at(now.date() + timedelta(days=2)), refresh=True)
    _snapshot.update(events=data["events"], at=now)


async def start(orch) -> None:
    """Keep a small snapshot of today+tomorrow warm (for context()); quiet when nothing is connected."""
    while True:
        if cal.calendar_accounts() and auth.client_config():
            try:
                await _refresh_snapshot()
            except Exception as exc:  # token expiry etc. — doctor reports it
                log.info("calendar snapshot refresh failed: %r", exc)
        await asyncio.sleep(600)


async def briefing(orch) -> dict | None:
    if not cal.calendar_accounts():
        return None
    now = tp.now()
    try:
        data = await cal.day_events(now.date())
    except Exception as exc:
        return {"title": "Calendar", "lines": [f"Couldn't read your calendar: {exc}"], "items": [], "priority": 10}
    events = data["events"]
    lines = [cal.event_line(e, show_calendar=len({x['calendar_key'] for x in events}) > 1)[2:] for e in events]
    if not lines:
        lines = ["Nothing on the calendar today."]
    busy = cal.busy_intervals(events)
    hours = sum(((b - a).total_seconds() for a, b in busy), 0.0) / 3600
    if events:
        lines.append(f"~{hours:.1f}h of meetings/blocks.")
    for err in data["errors"]:
        lines.append(f"⚠️ {err.get('account')}: {err.get('error')}")
    return {"title": "Today's calendar", "lines": lines, "items": events, "priority": 10}


_CONTEXT_HINT = re.compile(r"\b(today|tomorrow|tonight|this week|schedule|plan|free|busy|when|calendar|meeting|"
                           r"time|study|work on)\b", re.I)


def context(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    events = _snapshot.get("events") or []
    if not events or not _CONTEXT_HINT.search(message or ""):
        return ""
    now = tp.now()
    upcoming = [e for e in events if tp.parse_iso(e["end"]) > now][:8]
    if not upcoming:
        return ""
    lines = []
    for e in upcoming:
        s = tp.parse_iso(e["start"])
        when = "all day" if e["all_day"] else tp.fmt_range(s, tp.parse_iso(e["end"]))
        lines.append(f"- {tp.fmt_day(s.date())} {when}: {e['title'][:60]}")
    return "Calendar (next events, local time):\n" + "\n".join(lines)


async def doctor(orch) -> list[dict]:
    out: list[dict] = []
    cfg = auth.client_config()
    out.append({"name": "Google OAuth client", "ok": cfg is not None,
                "detail": "client id + secret in Keychain" if cfg else "not configured",
                **({} if cfg else {"fix": "Integrations → Google: paste your Desktop-app client ID + secret"})})
    accts = auth.accounts()
    out.append({"name": "Google accounts", "ok": bool(accts),
                "detail": ", ".join(f"{a['email']} ({'+'.join(a['services']) or 'no scopes'})" for a in accts)
                or "none connected",
                **({} if accts else {"fix": "Integrations → Google → Connect account"})})
    if cfg is None:
        return out
    for a in accts:
        name = f"Google token · {a['email']}"
        if a.get("needs_reconnect"):
            out.append({"name": name, "ok": False, "detail": a.get("last_error") or "needs reconnect",
                        "fix": "Integrations → Google → Reconnect (Testing-mode apps expire tokens after 7 days)"})
            continue
        try:
            await asyncio.wait_for(auth.access_token(a["email"], "openid"), timeout=10)
            out.append({"name": name, "ok": True, "detail": "refresh works"})
        except Exception as exc:
            out.append({"name": name, "ok": False, "detail": str(exc)[:200],
                        "fix": "Integrations → Google → Reconnect"})
    return out


async def handle_chat(orch, req, decision):
    return await google_chat.handle_chat(orch, req, decision)
