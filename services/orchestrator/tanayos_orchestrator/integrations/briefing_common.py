"""Shared plumbing for the daily briefing + weekly summary: settings/state files, the "Inbox" topic chat,
notifications and local-time helpers. No LLMs here."""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from tanayos_core import notify as core_notify
from tanayos_core.models import ChatMessage, Event

log = logging.getLogger("tanayos.briefing")

INBOX_TITLE = "Inbox"
INBOX_TOPIC = "topic-inbox"
DEFAULT_WEB_URL = "http://127.0.0.1:4100"

DEFAULT_SETTINGS: dict[str, Any] = {
    "daily": {
        "enabled": True,
        "time": "08:00",  # local
        "intro": True,  # 1–2 sentence local-model (qwen) intro; skipped silently when Ollama is down
        "notify": True,
        # section toggles: TanayOS's own ("claude", "attention", "usage") + any integration source name
        # (google, gmail, todoist, school, deploys, memory, doctor…). Missing key = enabled.
        "sections": {},
    },
    "weekly": {
        "enabled": True,
        "weekday": 6,  # Monday=0 … Sunday=6
        "time": "18:00",  # local
        "writer": "auto",  # auto (claude → gemini → local) | claude | gemini | local | facts
        "allow_gemini": True,
        "claude_model": "",  # empty = the CLI's default model
        "skip_claude_above_percent": 90,  # don't spend Claude when the 5h window is already this full
        "notify": True,
    },
}

OWN_SECTIONS = {"claude": "Claude finished", "attention": "Needs you", "usage": "Claude usage"}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def valid_hhmm(s: Any) -> bool:
    return isinstance(s, str) and re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", s.strip()) is not None


def parse_hhmm(s: str, default: str = "08:00") -> time:
    s = s if valid_hhmm(s) else default
    h, m = s.strip().split(":")
    return time(int(h), int(m))


class BriefingStore:
    """data/briefing.json = {"settings": {...}, "state": {...}} (atomic writes)."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "briefing.json"

    def _read(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text())
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, raw: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(raw, indent=1, sort_keys=True, default=str))
            os.replace(tmp, self.path)
        except OSError as exc:
            log.error("could not write %s: %r", self.path, exc)

    def settings(self) -> dict[str, Any]:
        return _merge(DEFAULT_SETTINGS, self._read().get("settings") or {})

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        raw = self._read()
        clean: dict[str, Any] = {}
        for part in ("daily", "weekly"):
            p = patch.get(part)
            if not isinstance(p, dict):
                continue
            allowed = DEFAULT_SETTINGS[part]
            q: dict[str, Any] = {}
            for k, v in p.items():
                if k not in allowed:
                    continue
                if k == "time":
                    if not valid_hhmm(v):
                        raise ValueError(f"{part}.time must be HH:MM (24h), got {v!r}")
                    h, m = v.strip().split(":")
                    v = f"{int(h):02d}:{int(m):02d}"
                elif k == "weekday":
                    if not isinstance(v, int) or not 0 <= v <= 6:
                        raise ValueError("weekly.weekday must be 0 (Mon) … 6 (Sun)")
                elif k == "writer":
                    if v not in ("auto", "claude", "gemini", "local", "facts"):
                        raise ValueError("weekly.writer must be auto|claude|gemini|local|facts")
                elif k == "sections":
                    if not isinstance(v, dict):
                        raise ValueError("daily.sections must be an object {name: bool}")
                    v = {str(sk): bool(sv) for sk, sv in v.items()}
                elif k == "skip_claude_above_percent":
                    v = max(0, min(100, int(v)))
                elif k == "claude_model":
                    v = str(v or "").strip()
                    if v and not re.fullmatch(r"[A-Za-z0-9._\-\[\]]+", v):
                        raise ValueError("weekly.claude_model has unexpected characters")
                elif isinstance(allowed[k], bool):
                    v = bool(v)
                q[k] = v
            clean[part] = q
        raw["settings"] = _merge(raw.get("settings") or {}, clean)
        self._write(raw)
        return self.settings()

    def state(self) -> dict[str, Any]:
        return dict(self._read().get("state") or {})

    def set_state(self, **kw: Any) -> dict[str, Any]:
        raw = self._read()
        st = dict(raw.get("state") or {})
        st.update(kw)
        raw["state"] = st
        self._write(raw)
        return st


def store(orch) -> BriefingStore:
    return BriefingStore(Path(orch.settings.data_dir))


# ------------------------------------------------------------------ time
def local_now() -> datetime:
    return datetime.now().astimezone()


def daily_due(now_local: datetime, settings: dict, state: dict) -> bool:
    """Once per local day, on the first check at/after the configured time (covers a Mac that slept through it)."""
    d = settings.get("daily") or {}
    if not d.get("enabled", True):
        return False
    if now_local.time() < parse_hhmm(d.get("time", "08:00")):
        return False
    return state.get("last_daily_date") != now_local.date().isoformat()


def iso_week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_bounds(week: str) -> tuple[datetime, datetime]:
    """Local Monday 00:00 … next Monday 00:00 of an ISO week label like 2026-W41."""
    m = re.fullmatch(r"(\d{4})-W(\d{2})", week or "")
    if not m:
        raise ValueError(f"week must look like 2026-W41, got {week!r}")
    monday = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
    tz = local_now().tzinfo
    start = datetime.combine(monday, time(0, 0)).replace(tzinfo=tz)
    return start, start + timedelta(days=7)


def weekly_slot(now_local: datetime, settings: dict) -> datetime:
    """The most recent scheduled weekly slot (e.g. Sunday 18:00 local) at or before now."""
    w = settings.get("weekly") or {}
    t = parse_hhmm(w.get("time", "18:00"), "18:00")
    wd = int(w.get("weekday", 6))
    days_back = (now_local.weekday() - wd) % 7
    slot = datetime.combine(now_local.date() - timedelta(days=days_back), t).replace(tzinfo=now_local.tzinfo)
    if slot > now_local:
        slot -= timedelta(days=7)
    return slot


def weekly_due(now_local: datetime, settings: dict, state: dict, catch_up_hours: float = 36) -> str | None:
    """ISO week label to generate now, or None. Catches up after sleep, but not days later."""
    w = settings.get("weekly") or {}
    if not w.get("enabled", True):
        return None
    slot = weekly_slot(now_local, settings)
    if now_local - slot > timedelta(hours=catch_up_hours):
        return None
    label = iso_week(slot.date())
    return None if state.get("last_weekly_week") == label else label


# ------------------------------------------------------------------ inbox chat
def ensure_inbox(orch) -> str:
    """The Inbox custom topic's canonical chat id. Reuses a topic titled "Inbox" (whoever created it — the Gmail
    integration may get there first), else creates `topic-inbox`. Safe against a concurrent create."""
    db = orch.db
    for r in db.custom_topics():
        if r["id"] == INBOX_TOPIC or (r["title"] or "").strip().lower() == INBOX_TITLE.lower():
            return db.ensure_topic_chat(r["id"], r["title"])
    try:
        db.create_topic(INBOX_TOPIC, INBOX_TITLE)
    except sqlite3.IntegrityError:
        pass  # created concurrently
    return db.ensure_topic_chat(INBOX_TOPIC, INBOX_TITLE)


async def post_inbox(orch, content: str, *, provider: str = "system") -> ChatMessage:
    """Persist an assistant message in the Inbox chat and publish it as chat.message."""
    conv = ensure_inbox(orch)
    m = ChatMessage(conversation_id=conv, role="assistant", content=content, provider=provider)
    orch.db.save_chat(m)
    try:
        await orch.bus.publish(Event(type="chat.message", data=m.model_dump(mode="json")))
    except Exception as exc:
        log.error("could not publish inbox message: %r", exc)
    return m


def web_url(orch) -> str:
    try:
        return (orch.settings.get("TANAYOS_WEB_URL") or DEFAULT_WEB_URL).rstrip("/")
    except Exception:
        return DEFAULT_WEB_URL


def notify(orch, title: str, message: str, *, path: str = "/summary", group: str = "tanayos-briefing") -> bool:
    """One macOS notification (never raises; disabled in tests via TANAYOS_NOTIFY=0)."""
    try:
        return core_notify.macos_notify(title, message, open_url=web_url(orch) + path, group=group)
    except Exception as exc:
        log.warning("briefing notification failed: %r", exc)
        return False
