"""School deadlines: Brightspace (calendar subscription feed) + Gradescope (TanayOS Chrome extension sync).

- Brightspace: the user pastes the secret iCal URL (Calendar → Subscribe). Stored in the Keychain as
  "school:brightspace_ical"; polled every 30 min; parsed by school_ics. TanayOS never asks for or stores Purdue
  passwords and never logs in anywhere.
- Gradescope: the extension's content script reads the assignments table on Gradescope pages the user opens while
  logged in and POSTs it to /api/integrations/school/gradescope/sync.
- Storage: data/school.sqlite (school_store). Duplicates across the two sources are merged by course + normalized
  title + due time.
- Reminders: 3 days / 1 day / 3 hours before each unsubmitted deadline (configurable), deduped across restarts.
  Optional Todoist push via todoist.add_task(…, source="school", source_id=uid).
- Chat ("what's due this week", "when is my CS373 homework due", "any deadlines tomorrow"), briefing ("Due soon"),
  and context for class topics ("class-cs373").
See integrations/__init__.py for the plug-in contract."""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import os
import re
import time as _time
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .school_ics import classify, clean_title, course_for, expand, find_codes, normalize_code, normalize_title, parse_ics
from .school_store import Deadline, SchoolStore, iso, merge, parse_iso, utcnow

log = logging.getLogger("tanayos.integrations.school")

router = APIRouter(prefix="/api/integrations/school", tags=["school"])

SECRET_KEY = "school:brightspace_ical"
ICS_INTERVAL_S = 30 * 60
TICK_S = 5 * 60
UI_DEADLINES = "http://127.0.0.1:4100/deadlines"
WINDOW_PAST = timedelta(days=30)
WINDOW_FUTURE = timedelta(days=180)
MAX_ICS_BYTES = 5_000_000

# ------------------------------------------------------------------ helpers


def local_tz() -> tzinfo:
    """TANAYOS_SCHOOL_TZ, else the Mac's zone (/etc/localtime), else Purdue's (Eastern, Indiana)."""
    name = os.environ.get("TANAYOS_SCHOOL_TZ") or os.environ.get("TZ")
    if not name:
        try:
            link = os.readlink("/etc/localtime")
            if "zoneinfo/" in link:
                name = link.split("zoneinfo/", 1)[1]
        except OSError:
            pass
    try:
        return ZoneInfo(name or "America/Indiana/Indianapolis")
    except Exception:
        return ZoneInfo("America/Indiana/Indianapolis")


_stores: dict[Path, SchoolStore] = {}


def _data_dir(orch) -> Path:
    try:
        return Path(orch.settings.data_dir)
    except AttributeError:
        return Path(os.environ.get("TANAYOS_DATA_DIR") or Path(__file__).resolve().parents[4] / "data")


def store(orch) -> SchoolStore:
    path = _data_dir(orch) / "school.sqlite"
    st = _stores.get(path)
    if st is None:
        st = _stores[path] = SchoolStore(path)
    return st


def _secrets():
    from .. import secrets_store
    return secrets_store


def _notify(title: str, message: str, *, subtitle: str | None = None, open_url: str | None = None,
            group: str | None = None) -> bool:
    try:
        from tanayos_core.notify import macos_notify
    except Exception:
        return False
    return macos_notify(title, message, subtitle=subtitle, open_url=open_url, group=group)


def fmt_due(due: datetime, now: datetime | None = None, tz: tzinfo | None = None) -> str:
    tz = tz or local_tz()
    loc = due.astimezone(tz)
    now_loc = (now or utcnow()).astimezone(tz)
    clock = loc.strftime("%-I:%M %p") if loc.minute else loc.strftime("%-I %p")
    days = (loc.date() - now_loc.date()).days
    if days == 0:
        day = "today"
    elif days == 1:
        day = "tomorrow"
    elif days == -1:
        day = "yesterday"
    elif 1 < days < 7:
        day = loc.strftime("%a")
    else:
        day = loc.strftime("%a %b %-d")
    return f"{day} {clock}"


def fmt_rel(due: datetime, now: datetime | None = None) -> str:
    secs = (due - (now or utcnow())).total_seconds()
    past = secs < 0
    secs = abs(secs)
    if secs < 3600:
        s = f"{max(1, round(secs / 60))} min"
    elif secs < 48 * 3600:
        h = round(secs / 3600)
        s = f"{h} hour{'s' if h != 1 else ''}"
    else:
        d = round(secs / 86400)
        s = f"{d} days"
    return f"{s} ago" if past else f"in {s}"


def known_codes(orch) -> list[str]:
    """Course codes the Classes integration knows (best effort; any shape). [] when Classes isn't available."""
    try:
        from . import classes_store as mod  # list_classes(orch) -> [ClassInfo(code="cs373", …)]
    except Exception:
        try:
            from . import load
            mod = load().get("classes")
        except Exception:
            return []
    if mod is None or not hasattr(getattr(orch, "db", None), "child_topics"):
        return []
    for name in ("list_classes", "all_classes", "classes", "get_classes"):
        fn = getattr(mod, name, None)
        if not callable(fn):
            continue
        try:
            try:
                res = fn(orch)
            except TypeError:
                res = fn()
            if inspect.iscoroutine(res):
                res.close()
                return []
            out = []
            for c in res or []:
                raw = c if isinstance(c, str) else (c.get("code") or c.get("id") or c.get("title") or ""
                                                     if isinstance(c, dict) else getattr(c, "code", "") or getattr(c, "id", ""))
                code = normalize_code(str(raw).replace("class-", "")) if raw else None
                if code:
                    out.append(code)
            return out
        except Exception:
            log.debug("classes.%s failed", name, exc_info=True)
            return []
    return []


def merged(orch, *, past: timedelta = timedelta(days=7), future: timedelta = timedelta(days=120),
           now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or utcnow()
    st = store(orch)
    items = merge(st.rows(since=now - past - timedelta(hours=12), until=now + future + timedelta(hours=12)),
                  st.done_keys())
    lo, hi = iso(now - past), iso(now + future)
    out = []
    for it in items:
        if not (lo <= it["due_at"] <= hi):
            continue
        it["overdue"] = it["due_at"] < iso(now) and not it["done"]
        out.append(it)
    return out


# ------------------------------------------------------------------ Brightspace


def _ics_url_ok(url: str) -> str:
    url = (url or "").strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        raise ValueError("Paste the https:// calendar feed link from Brightspace (Calendar → Subscribe).")
    if len(url) > 2000:
        raise ValueError("That link is too long.")
    return url


def mask_url(url: str | None) -> str | None:
    if not url:
        return None
    p = urlsplit(url)
    return f"{p.netloc}/…{p.path[-12:]}?•••" if p.query else f"{p.netloc}/…{p.path[-12:]}"


async def fetch_ics(url: str) -> str:
    """GET the feed. Errors never include the (secret) URL."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "TanayOS/1.0 (calendar subscription)"}) as c:
            r = await c.get(url)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"could not reach Brightspace ({type(exc).__name__})") from None
    if r.status_code != 200:
        raise RuntimeError(f"Brightspace answered HTTP {r.status_code} — the feed link may have been reset")
    text = r.text[:MAX_ICS_BYTES]
    if "BEGIN:VCALENDAR" not in text[:2000].upper():
        raise RuntimeError("that link didn't return a calendar (Brightspace may have shown a login page)")
    return text


_URL_IN_TEXT = re.compile(r"https://[^\s<>\"')]+")


def deadlines_from_ics(text: str, *, now: datetime | None = None, known: list[str] | None = None,
                       tz: tzinfo | None = None) -> list[Deadline]:
    tz = tz or local_tz()
    now = now or utcnow()
    out: dict[str, Deadline] = {}
    for ev in parse_ics(text, tz):
        title, kind = clean_title(ev.summary)
        if kind == "start" or not title:
            continue
        course = course_for(ev.summary, ev.location, ev.categories, ev.description[:400], known=known)
        typ = classify(title, ev.categories, ev.description[:200])
        if kind == "event" and typ == "other":
            continue  # lectures, office hours, … aren't deadlines
        url = ev.url
        if not url:
            m = _URL_IN_TEXT.search(ev.description or "")
            url = m.group(0) if m else ""
        for s, e in expand(ev, now - WINDOW_PAST, now + WINDOW_FUTURE):
            due = s
            if kind == "deadline" and e is not None and timedelta(0) < e - s <= timedelta(days=2) and not ev.all_day:
                due = e
            uid = "bs:" + ev.uid + (f"@{iso(s)}" if ev.rrule else "")
            if ev.recurrence_id:
                uid = "bs:" + ev.uid + f"@{iso(s)}"
            out[uid] = Deadline(uid=uid, source="brightspace", course=course, title=title[:200], type=typ,
                                due_at=due, url=url[:1000], scope="feed", course_name=ev.location[:160])
    return list(out.values())


async def sync_brightspace(orch, *, url: str | None = None) -> dict[str, Any]:
    st = store(orch)
    info = dict(st.get_kv("brightspace", {}) or {})
    info["last_attempt"] = iso(utcnow())
    try:
        if url is None:
            url = await asyncio.to_thread(_secrets().get_secret, SECRET_KEY)
        if not url:
            raise RuntimeError("no Brightspace calendar link saved")
        text = await fetch_ics(url)
        items = deadlines_from_ics(text, known=known_codes(orch))
        res = st.replace_source("brightspace", items)
        info.update({"ok": True, "error": None, "last_sync": iso(utcnow()), "count": res["total"],
                     "added": res["added"], "removed": res["removed"]})
    except Exception as exc:
        log.warning("brightspace sync failed: %s", exc)
        info.update({"ok": False, "error": str(exc)[:300]})
    st.set_kv("brightspace", info)
    return info


# ------------------------------------------------------------------ Gradescope


def _gs_url(url: str) -> str:
    p = urlsplit(url or "")
    if p.scheme == "https" and (p.netloc == "gradescope.com" or p.netloc.endswith(".gradescope.com")):
        return url[:1000]
    return ""


_GS_FORMATS = ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M %z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M%z")


def parse_gs_due(raw: str | None, tz: tzinfo | None = None) -> datetime | None:
    """Gradescope `datetime` attributes ("2026-10-16 23:59:00 -0400"), ISO strings, or the visible text
    ("Oct 16 at 11:59PM" — year inferred, local zone)."""
    if not raw:
        return None
    s = str(raw).strip()
    for f in _GS_FORMATS:
        try:
            return datetime.strptime(s, f).astimezone(timezone.utc)
        except ValueError:
            pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz or local_tz())
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass
    m = re.search(r"([A-Z][a-z]{2})\w*\s+(\d{1,2})(?:,?\s*(\d{4}))?\s*(?:at\s*)?(\d{1,2}):(\d{2})\s*([AaPp][Mm])", s)
    if not m:
        return None
    tz = tz or local_tz()
    now = utcnow().astimezone(tz)
    try:
        month = datetime.strptime(m.group(1), "%b").month
    except ValueError:
        return None
    hour = int(m.group(4)) % 12 + (12 if m.group(6).lower() == "pm" else 0)
    year = int(m.group(3)) if m.group(3) else now.year
    try:
        dt = datetime(year, month, int(m.group(2)), hour, int(m.group(5)), tzinfo=tz)
    except ValueError:
        return None
    if not m.group(3) and dt < now - timedelta(days=180):
        dt = dt.replace(year=year + 1)
    return dt.astimezone(timezone.utc)


_SUBMITTED_RE = re.compile(r"\b(submitted|graded|\d+(\.\d+)?\s*/\s*\d+(\.\d+)?)\b", re.I)
_NOT_SUBMITTED_RE = re.compile(r"\bno submission\b|\bnot submitted\b|\bmissing\b", re.I)


class GsCourse(BaseModel):
    id: str = ""
    code: str = ""  # Gradescope short name, e.g. "CS 37300"
    name: str = ""
    term: str = ""


class GsAssignment(BaseModel):
    course_id: str = ""
    course: str = ""
    course_name: str = ""
    assignment_id: str = ""
    title: str
    due_at: str | None = None
    due_text: str | None = None
    status: str = ""
    submitted: bool | None = None
    url: str = ""


class GsSync(BaseModel):
    page: str = ""  # "dashboard" | "course"
    courses: list[GsCourse] = Field(default_factory=list, max_length=200)
    assignments: list[GsAssignment] = Field(default_factory=list, max_length=2000)
    complete_course_ids: list[str] = Field(default_factory=list, max_length=200)  # their full table was read


def gradescope_items(body: GsSync, known: list[str] | None = None,
                     stored_courses: list[dict] | None = None) -> tuple[list[Deadline], int]:
    courses = {c["id"]: GsCourse(**{k: str(c.get(k) or "") for k in ("id", "code", "name", "term")})
               for c in stored_courses or [] if isinstance(c, dict) and c.get("id")}
    courses.update({c.id: c for c in body.courses if c.id and (c.code or c.id not in courses)})
    out: dict[str, Deadline] = {}
    skipped = 0
    for a in body.assignments:
        due = parse_gs_due(a.due_at) or parse_gs_due(a.due_text)
        if due is None:
            skipped += 1
            continue
        c = courses.get(a.course_id)
        short = a.course or (c.code if c else "")
        name = a.course_name or (c.name if c else "")
        code = normalize_code(short) if short else None
        if not code:
            code = course_for(name, a.title, known=known)
        status = (a.status or "").strip()[:80]
        submitted = a.submitted if a.submitted is not None else bool(
            _SUBMITTED_RE.search(status) and not _NOT_SUBMITTED_RE.search(status))
        ident = a.assignment_id or normalize_title(a.title) or hashlib.sha1(a.title.encode()).hexdigest()[:10]
        uid = f"gs:{a.course_id or code or 'x'}:{ident}"
        out[uid] = Deadline(uid=uid, source="gradescope", course=code or "", title=a.title.strip()[:200],
                            type=classify(a.title), due_at=due, url=_gs_url(a.url), submitted=submitted,
                            status=status, scope=a.course_id, course_name=(name or short)[:160])
    return list(out.values()), skipped


# ------------------------------------------------------------------ reminders / Todoist


def reminder_hours(settings: dict) -> list[float]:
    hrs = []
    for h in settings.get("reminders_hours") or []:
        try:
            v = float(h)
        except (TypeError, ValueError):
            continue
        if 0 < v <= 24 * 14:
            hrs.append(v)
    return sorted(set(hrs), reverse=True)


def _hours_label(h: float) -> str:
    if h >= 24 and h % 24 == 0:
        d = int(h // 24)
        return f"{d} day{'s' if d != 1 else ''}"
    return f"{h:g} hour{'s' if h != 1 else ''}"


def check_reminders(orch, now: datetime | None = None) -> list[dict[str, Any]]:
    """Send at most one reminder per deadline per threshold (the most imminent one that has passed), remembering
    every passed threshold in school.sqlite so restarts never repeat them. Submitted / done → nothing."""
    st = store(orch)
    settings = st.settings()
    if not settings.get("notifications", True):
        return []
    hours = reminder_hours(settings)
    if not hours:
        return []
    now = now or utcnow()
    skip = set(settings.get("skip_types") or [])
    sent = []
    for it in merged(orch, past=timedelta(0), future=timedelta(hours=max(hours)), now=now):
        if it["done"] or it["type"] in skip:
            continue
        due = parse_iso(it["due_at"])
        left = due - now
        if left <= timedelta(0):
            continue
        passed = [h for h in hours if left <= timedelta(hours=h)]
        if not passed:
            continue
        keys = {h: f"{it['key']}|{h:g}|{it['due_at']}" for h in passed}
        smallest = min(passed)
        fire = not st.was_notified(keys[smallest])
        for k in keys.values():
            st.mark_notified(k)
        if not fire:
            continue
        course = it["course"] or "Class"
        title = f"{course} · {it['title']}"
        msg = f"Due {fmt_rel(due, now)} — {fmt_due(due, now)}"
        ok = _notify(title, msg, subtitle=it["type"].capitalize() if it["type"] != "other" else None,
                     open_url=it["url"] or UI_DEADLINES,
                     group="tanayos-school-" + hashlib.sha1(it["key"].encode()).hexdigest()[:10])
        sent.append({"key": it["key"], "hours": smallest, "title": title, "message": msg, "delivered": ok})
    return sent


def _todoist_add():
    try:
        from . import load
        mod = load().get("todoist")
    except Exception:
        mod = None
    if mod is None:
        try:
            from . import todoist as mod  # type: ignore[no-redef]
        except Exception:
            return None
    fn = getattr(mod, "add_task", None)
    return fn if callable(fn) else None


async def push_todoist(orch, now: datetime | None = None, *, limit: int = 20) -> list[str]:
    """Optional: one Todoist task per upcoming unsubmitted deadline (next 30 days). Missing Todoist → no-op."""
    st = store(orch)
    if not st.settings().get("todoist"):
        return []
    fn = _todoist_add()
    if fn is None:
        return []
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        params = {}
    var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    now = now or utcnow()
    pushed = []
    for it in merged(orch, past=timedelta(0), future=timedelta(days=30), now=now):
        if it["done"] or st.was_pushed(it["key"]) or len(pushed) >= limit:
            continue
        due = parse_iso(it["due_at"])
        content = f"{it['course']} {it['title']}".strip()
        cand = {
            "content": content,
            "description": it["url"] or "",
            "due_datetime": it["due_at"],
            "due": it["due_at"],
            "due_string": due.astimezone(local_tz()).strftime("%Y-%m-%d %H:%M"),
            "source": "school",
            "source_id": it["uid"],
            "labels": ["school"] + ([it["course"]] if it["course"] else []),
        }
        if var_kw:
            kwargs = {k: cand[k] for k in ("content", "description", "due_datetime", "source", "source_id")}
        else:
            kwargs = {k: v for k, v in cand.items() if k in params}
            if "due_datetime" in kwargs and "due" in kwargs:
                kwargs.pop("due")
        try:
            res = fn(orch, **kwargs)
            if inspect.isawaitable(res):
                res = await res
        except Exception as exc:
            log.warning("todoist push failed for %s: %r", it["key"], exc)
            break
        if res is None or res is False:
            break  # not connected — try again next tick
        ref = res.get("id") if isinstance(res, dict) else getattr(res, "id", "") or ""
        st.mark_pushed(it["key"], str(ref or ""))
        pushed.append(it["key"])
    return pushed


# ------------------------------------------------------------------ background loop


async def start(orch) -> None:
    await asyncio.sleep(5)
    last_ics = 0.0
    while True:
        st = store(orch)
        if st.get_kv("brightspace_configured") and _time.monotonic() - last_ics >= ICS_INTERVAL_S:
            last_ics = _time.monotonic()
            await sync_brightspace(orch)
        try:
            check_reminders(orch)
        except Exception:
            log.exception("school reminders failed")
        try:
            await push_todoist(orch)
        except Exception:
            log.exception("school todoist push failed")
        await asyncio.sleep(TICK_S)


# ------------------------------------------------------------------ REST


def _orch(request: Request):
    return request.app.state.orch


async def _status(orch) -> dict[str, Any]:
    st = store(orch)
    url = await asyncio.to_thread(_secrets().get_secret, SECRET_KEY) if st.get_kv("brightspace_configured") else None
    bs = dict(st.get_kv("brightspace", {}) or {})
    gs = dict(st.get_kv("gradescope", {}) or {})
    host = urlsplit(url).netloc if url else None
    return {
        "brightspace": {**bs, "configured": bool(url), "url_hint": mask_url(url),
                        "host_ok": bool(host and host.endswith("brightspace.com")), "count": st.count("brightspace")},
        "gradescope": {**gs, "count": st.count("gradescope")},
        "settings": st.settings(),
        "todoist_available": _todoist_add() is not None,
        "total": st.count(),
    }


@router.get("/status")
async def get_status(request: Request):
    return await _status(_orch(request))


class IcalBody(BaseModel):
    url: str


@router.post("/brightspace")
async def set_brightspace(body: IcalBody, request: Request):
    orch = _orch(request)
    try:
        url = _ics_url_ok(body.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    info = await sync_brightspace(orch, url=url)
    if not info.get("ok"):
        raise HTTPException(400, f"Couldn't read that feed: {info.get('error')}. Nothing was saved.")
    await asyncio.to_thread(_secrets().set_secret, SECRET_KEY, url)
    store(orch).set_kv("brightspace_configured", True)
    return await _status(orch)


@router.delete("/brightspace")
async def delete_brightspace(request: Request, purge: bool = True):
    orch = _orch(request)
    await asyncio.to_thread(_secrets().delete_secret, SECRET_KEY)
    st = store(orch)
    st.set_kv("brightspace_configured", False)
    st.set_kv("brightspace", {})
    if purge:
        st.delete_source("brightspace")
    return await _status(orch)


@router.post("/brightspace/sync")
async def brightspace_sync_now(request: Request):
    orch = _orch(request)
    if not store(orch).get_kv("brightspace_configured"):
        raise HTTPException(409, "Brightspace isn't connected yet — paste the calendar feed link first.")
    await sync_brightspace(orch)
    return await _status(orch)


def _origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    if origin.startswith("chrome-extension://"):
        return True
    try:
        allowed = set(request.app.state.orch.settings.cors_origins)
    except AttributeError:
        allowed = set()
    return origin in allowed


@router.post("/gradescope/sync")
async def gradescope_sync(body: GsSync, request: Request):
    """From the TanayOS extension (content script on gradescope.com → service worker → here)."""
    if not _origin_allowed(request):
        raise HTTPException(403, "Gradescope sync is only accepted from the TanayOS extension.")
    orch = _orch(request)
    st = store(orch)
    info = dict(st.get_kv("gradescope", {}) or {})
    items, skipped = gradescope_items(body, known_codes(orch), info.get("courses") or [])
    complete = [c for c in body.complete_course_ids if c]
    res = st.replace_source("gradescope", items, scopes=complete)
    courses = {c["id"]: c for c in info.get("courses", []) if isinstance(c, dict) and c.get("id")}
    for c in body.courses:
        if c.id:
            prev = courses.get(c.id, {})
            courses[c.id] = {"id": c.id, "code": (normalize_code(c.code) or c.code) or prev.get("code", ""),
                             "name": c.name or prev.get("name", ""), "term": c.term or prev.get("term", ""),
                             "synced_at": prev.get("synced_at")}
    for cid in complete:
        if cid in courses:
            courses[cid]["synced_at"] = iso(utcnow())
    info.update({"last_sync": iso(utcnow()), "page": body.page, "courses": list(courses.values())[:100],
                 "last_count": len(items), "skipped_no_due": skipped})
    st.set_kv("gradescope", info)
    return {"ok": True, "received": len(body.assignments), "stored": res["total"], "added": res["added"],
            "removed": res["removed"], "skipped_no_due": skipped, "last_sync": info["last_sync"],
            "count": st.count("gradescope")}


@router.get("/deadlines")
async def list_deadlines(request: Request, days: int = 120, past_days: int = 7, course: str | None = None):
    orch = _orch(request)
    now = utcnow()
    items = merged(orch, past=timedelta(days=max(0, min(past_days, 365))),
                   future=timedelta(days=max(1, min(days, 365))), now=now)
    if course:
        want = normalize_code(course) or course.upper()
        items = [i for i in items if i["course"] == want]
    st = store(orch)
    return {
        "now": iso(now),
        "tz": str(local_tz()),
        "deadlines": items,
        "courses": sorted({i["course"] for i in items if i["course"]}),
        "brightspace": {"configured": bool(st.get_kv("brightspace_configured")),
                        **{k: v for k, v in (st.get_kv("brightspace", {}) or {}).items() if k in
                           ("last_sync", "ok", "error")}},
        "gradescope": {k: v for k, v in (st.get_kv("gradescope", {}) or {}).items() if k in ("last_sync",)},
    }


class DoneBody(BaseModel):
    key: str
    done: bool = True


@router.post("/deadlines/done")
async def mark_done(body: DoneBody, request: Request):
    store(_orch(request)).set_done(body.key, body.done)
    return {"ok": True, "key": body.key, "done": body.done}


class SettingsBody(BaseModel):
    reminders_hours: list[float] | None = None
    notifications: bool | None = None
    todoist: bool | None = None
    skip_types: list[str] | None = None


@router.get("/settings")
async def get_settings(request: Request):
    return store(_orch(request)).settings()


@router.patch("/settings")
async def patch_settings(body: SettingsBody, request: Request):
    patch = body.model_dump(exclude_none=True)
    if "reminders_hours" in patch:
        hrs = reminder_hours({"reminders_hours": patch["reminders_hours"]})
        if len(hrs) > 6:
            raise HTTPException(422, "At most 6 reminder times.")
        if len(hrs) != len(set(patch["reminders_hours"])):
            raise HTTPException(422, "Reminder times must be between 0 and 336 hours.")
        patch["reminders_hours"] = hrs
    if "skip_types" in patch:
        patch["skip_types"] = [t for t in patch["skip_types"] if t in ("assignment", "quiz", "exam", "discussion", "other")]
    return store(_orch(request)).update_settings(patch)


# ------------------------------------------------------------------ chat


_SCHOOL_WORDS = re.compile(r"\b(assignments?|homeworks?|hw\d*|quiz(?:zes)?|exams?|midterms?|finals?|labs?|projects?|"
                           r"discussions?|psets?|problem sets?|papers?)\b", re.I)
_DUE_WORDS = re.compile(r"\b(due|deadlines?|overdue|submit(?:ted)?)\b", re.I)
_TIME_WORDS = re.compile(r"\b(today|tonight|tomorrow|this week(?:end)?|next week|upcoming|coming up|soon|next \d+ days|"
                         r"rest of the week)\b", re.I)
_CODING_WORDS = re.compile(r"\b(fix|implement|refactor|bug|code|function|component|endpoint|api|deploy|commit|push|"
                           r"repo|script|feature|css|typescript|python|tsx|parser|sql)\b", re.I)


def _wants(message: str) -> bool:
    m = message or ""
    if len(m) > 400 or _CODING_WORDS.search(m):
        return False
    if re.search(r"\bdue\s+(to|diligence|process)\b", m, re.I) and not re.search(r"\bdue\s+(today|tomorrow)", m, re.I):
        return False
    codes = find_codes(m, upper_only=False)
    # "explain naive bayes for cs373 hw2" is a homework question for the class chat, not a deadline lookup
    if re.match(r"\s*(explain|how|why|what\s+is|what's\s+the\s+difference|help\s+me\s+(understand|with)|solve|walk\s+me)", m, re.I) \
            and not re.search(r"\b(due|deadline|when\s+is|submit)", m, re.I):
        return False
    if _DUE_WORDS.search(m):
        return True
    return bool(_SCHOOL_WORDS.search(m) and (codes or _TIME_WORDS.search(m)))


def _window(message: str, now: datetime, tz: tzinfo) -> tuple[datetime, datetime, str, bool]:
    """-> (start, end, label, explicit)."""
    m = message.lower()
    loc = now.astimezone(tz)
    sod = loc.replace(hour=0, minute=0, second=0, microsecond=0)
    if re.search(r"\b(overdue|missed|late)\b", m):
        return now - timedelta(days=14), now, "overdue", True
    if "tomorrow" in m:
        s = sod + timedelta(days=1)
        return s, s + timedelta(days=1) - timedelta(seconds=1), "tomorrow", True
    if re.search(r"\b(today|tonight)\b", m):
        return now, sod + timedelta(days=1) - timedelta(seconds=1), "today", True
    if "next week" in m:
        s = sod + timedelta(days=7 - loc.weekday())
        return s, s + timedelta(days=7) - timedelta(seconds=1), "next week", True
    if "this weekend" in m:
        s = sod + timedelta(days=max(0, 5 - loc.weekday()))
        return max(now, s), sod + timedelta(days=7 - loc.weekday()) - timedelta(seconds=1), "this weekend", True
    mm = re.search(r"next (\d{1,2}) days", m)
    if mm:
        return now, now + timedelta(days=int(mm.group(1))), f"in the next {int(mm.group(1))} days", True
    if re.search(r"\b(this week|rest of the week)\b", m):
        return now, sod + timedelta(days=7 - loc.weekday()) - timedelta(seconds=1), "this week", True
    return now, now + timedelta(days=7), "in the next 7 days", False


def _type_filter(message: str) -> str | None:
    m = message.lower()
    if re.search(r"\b(exams?|midterms?|finals?|tests?)\b", m):
        return "exam"
    if re.search(r"\bquiz", m):
        return "quiz"
    if re.search(r"\bdiscussions?\b", m):
        return "discussion"
    if re.search(r"\b(homeworks?|hw\d*|psets?|problem sets?|labs?|projects?)\b", m):
        return "assignment"
    return None


def _line(it: dict, now: datetime) -> str:
    due = parse_iso(it["due_at"])
    course = f"**{it['course']}** " if it["course"] else ""
    title = f"[{it['title']}]({it['url']})" if it["url"] else it["title"]
    if it["submitted"]:
        tail = " — ✓ submitted"
    elif it["done"]:
        tail = " — ✓ done"
    elif due < now:
        tail = " — **overdue**"
    else:
        tail = ""
    kind = f" ({it['type']})" if it["type"] in ("exam", "quiz") else ""
    return f"- {course}{title}{kind} — {fmt_due(due, now)} ({fmt_rel(due, now)}){tail}"


def answer(orch, message: str, now: datetime | None = None) -> str:
    now = now or utcnow()
    tz = local_tz()
    st = store(orch)
    if st.count() == 0:
        return ("I don't have any deadlines synced yet. Connect **Brightspace** in Integrations → School (paste your "
                "calendar feed link), and open **Gradescope** once with the TanayOS extension installed.")
    codes = find_codes(message, upper_only=False)
    start, end, label, explicit = _window(message, now, tz)
    if codes and not explicit:
        start, end, label = now, now + timedelta(days=60), "coming up"
    typ = _type_filter(message)
    items = merged(orch, past=max(timedelta(0), now - start), future=max(timedelta(0), end - now), now=now)
    items = [i for i in items if start <= parse_iso(i["due_at"]) <= end]
    if label == "overdue":
        items = [i for i in items if not i["done"]]
    if codes:
        items = [i for i in items if i["course"] in codes]
    if typ:
        typed = [i for i in items if i["type"] == typ]
        if typed:
            items = typed
    what = " ".join(codes) + (" " if codes else "")
    if not items:
        scope = f"{what}" if codes else ""
        if label == "overdue":
            return f"Nothing {scope}overdue.".replace("  ", " ")
        nxt = [i for i in merged(orch, past=timedelta(0), future=timedelta(days=120), now=now)
               if not i["done"] and (not codes or i["course"] in codes)]
        tail = f" Next up: {_line(nxt[0], now)[2:]}" if nxt else ""
        return f"Nothing {scope}due {label}.{tail}".replace("  ", " ")
    open_items = [i for i in items if not i["done"]]
    done_items = [i for i in items if i["done"]]
    lines: list[str] = []
    if message.strip().lower().startswith("when") and open_items:
        first = open_items[0]
        due = parse_iso(first["due_at"])
        lines.append(f"Your next {what}{(typ or 'deadline')} is **{first['title']}**, due **{fmt_due(due, now)}** "
                     f"({fmt_rel(due, now)}).")
        rest = open_items[1:5]
        if rest:
            lines += ["", "Also coming up:"] + [_line(i, now) for i in rest]
        return "\n".join(lines)
    head = f"**{what}due {label}**" if label != "overdue" else f"**{what}overdue**"
    lines.append(f"{head} — {len(open_items)} open" + (f", {len(done_items)} submitted/done" if done_items else ""))
    lines += [_line(i, now) for i in open_items[:12]]
    if len(open_items) > 12:
        lines.append(f"- …and {len(open_items) - 12} more on the Deadlines page.")
    lines += [_line(i, now) for i in done_items[:6]]
    return "\n".join(lines)


async def handle_chat(orch, req, decision):
    msg = getattr(req, "message", "") or ""
    if not _wants(msg):
        return None
    if getattr(decision, "intent", None) == "coding_task" and not find_codes(msg, upper_only=False):
        return None
    from tanayos_core.models import ChatMessage, RouterDecision
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=answer(orch, msg),
                       route=decision if isinstance(decision, RouterDecision) else None, provider="system")


# ------------------------------------------------------------------ briefing / context / doctor


async def briefing(orch) -> dict | None:
    st = store(orch)
    if st.count() == 0:
        return None
    now = utcnow()
    items = [i for i in merged(orch, past=timedelta(days=2), future=timedelta(days=3), now=now) if not i["done"]]
    lines = [_line(i, now)[2:] for i in items[:10]]
    if not lines:
        lines = ["Nothing due in the next 3 days."]
    return {"title": "Due soon", "lines": lines, "items": items[:10], "priority": 15}


def _topic_code(topic: str | None) -> str | None:
    if not topic:
        return None
    t = str(topic)
    if t.startswith("class-"):
        return normalize_code(t[len("class-"):].replace("-", ""))
    return None


def context(orch, *, project: str | None = None, topic: str | None = None, message: str = "") -> str:
    codes = []
    for c in (_topic_code(topic), _topic_code(project)):
        if c and c not in codes:
            codes.append(c)
    for c in find_codes(message or "", upper_only=False):
        if c not in codes:
            codes.append(c)
    if not codes:
        return ""
    st = store(orch)
    if st.count() == 0:
        return ""
    now = utcnow()
    items = [i for i in merged(orch, past=timedelta(days=3), future=timedelta(days=21), now=now)
             if i["course"] in codes and not (parse_iso(i["due_at"]) < now and i["done"])]
    out = []
    for code in codes[:3]:
        mine = [i for i in items if i["course"] == code][:6]
        if not mine:
            out.append(f"{code} deadlines: none in the next 3 weeks (synced from Brightspace/Gradescope).")
            continue
        out.append(f"{code} upcoming deadlines (synced from Brightspace/Gradescope):")
        for i in mine:
            due = parse_iso(i["due_at"])
            state = "submitted" if i["submitted"] else "done" if i["done"] else "OVERDUE" if due < now else "open"
            out.append(f"- {i['title']} ({i['type']}) — due {fmt_due(due, now)}, {state}")
    return "\n".join(out)


def doctor(orch) -> list[dict]:
    st = store(orch)
    bs = st.get_kv("brightspace", {}) or {}
    gs = st.get_kv("gradescope", {}) or {}
    out = []
    if not st.get_kv("brightspace_configured"):
        out.append({"name": "Brightspace calendar feed", "ok": False, "detail": "not connected",
                    "fix": "Integrations → School: paste the link from Brightspace Calendar → Subscribe."})
    else:
        last = bs.get("last_sync")
        stale = not last or utcnow() - parse_iso(last) > timedelta(hours=2)
        ok = bool(bs.get("ok")) and not stale
        out.append({"name": "Brightspace calendar feed", "ok": ok,
                    "detail": (f"{st.count('brightspace')} deadlines, synced {last}" if ok else
                               f"last error: {bs.get('error') or 'not synced in 2h'}"),
                    **({} if ok else {"fix": "If Brightspace reset the link, copy a new one from Calendar → Subscribe."})})
    last = gs.get("last_sync")
    out.append({"name": "Gradescope sync (extension)", "ok": bool(last),
                "detail": f"{st.count('gradescope')} assignments, last sync {last}" if last else "never synced",
                **({} if last else {"fix": "Reload the TanayOS extension, then open gradescope.com while logged in."})})
    return out
