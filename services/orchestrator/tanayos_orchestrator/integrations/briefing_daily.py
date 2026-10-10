"""Daily briefing: every integration's briefing() section + TanayOS's own (what Claude finished, projects that need
you, Claude usage), composed into deterministic markdown. Optional 1–2 sentence intro from the local model."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from tanayos_core.models import now

from . import briefing_common as common

log = logging.getLogger("tanayos.briefing.daily")

MAX_LINES = 8
INTRO_TIMEOUT_S = 25.0


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _one_line(s: Any, n: int = 160) -> str:
    t = " ".join(str(s or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _project_name(orch, pid: str | None) -> str:
    if not pid:
        return "No project"
    try:
        cfg = orch.project_config(pid)
        return cfg.name if cfg else pid
    except Exception:
        return pid


# ------------------------------------------------------------------ TanayOS's own facts
def ship_reports_since(orch, since: datetime) -> dict[str, dict]:
    """agent_id -> the latest ShipReport dict seen on ship.updated events since `since`."""
    out: dict[str, dict] = {}
    try:
        rows = orch.db.query(
            "SELECT data FROM events WHERE type='ship.updated' AND ts >= ? "
            "AND json_extract(data,'$.report') IS NOT NULL ORDER BY ts", (_iso(since),))
    except Exception as exc:
        log.error("ship report query failed: %r", exc)
        return out
    for r in rows:
        try:
            d = json.loads(r["data"])
        except ValueError:
            continue
        aid, rep = d.get("agent_id"), d.get("report")
        if aid and isinstance(rep, dict):
            out[aid] = rep
    return out


def claude_runs(orch, since: datetime, until: datetime | None = None) -> list[dict]:
    """Claude runs that finished (completed/failed) in [since, until): prompt, project, ship report."""
    until = until or now()
    try:
        rows = orch.db.query(
            "SELECT * FROM events WHERE type IN ('agent.completed','agent.failed') AND ts >= ? AND ts < ? "
            "ORDER BY ts", (_iso(since), _iso(until)))
    except Exception as exc:
        log.error("agent event query failed: %r", exc)
        return []
    reports = ship_reports_since(orch, since)
    seen: dict[str, dict] = {}
    for r in rows:
        aid = r["agent_id"]
        if not aid:
            continue
        try:
            data = json.loads(r["data"] or "{}")
        except ValueError:
            data = {}
        agent = None
        try:
            agent = orch.db.get_agent(aid)
        except Exception:
            pass
        pid = r["project_id"] or (agent.project_id if agent else None)
        prompt = (agent.task if agent else "") or ""
        title = ""
        tid = r["task_id"] or (agent.task_id if agent else None)
        if tid:
            try:
                t = orch.db.get_task(tid)
                title = t.title if t else ""
            except Exception:
                pass
        rep = reports.get(aid) or {}
        summary = rep.get("summary") or data.get("summary") or (agent.summary if agent else "") or ""
        seen[aid] = {
            "agent_id": aid,
            "project_id": pid,
            "project": _project_name(orch, pid),
            "status": "failed" if r["type"] == "agent.failed" else "completed",
            "title": _one_line(title or prompt.splitlines()[0] if (title or prompt) else "Claude run", 90),
            "prompt": prompt,
            "summary": summary,
            "finished_at": r["ts"],
            "fixed": [{"title": i.get("title", ""), "files": i.get("files") or [], "detail": i.get("detail", "")}
                      for i in rep.get("fixed") or [] if isinstance(i, dict)],
            "not_fixed": [{"title": i.get("title", ""), "blocker": i.get("blocker", "")}
                          for i in rep.get("not_fixed") or [] if isinstance(i, dict)],
            "commits": [c for c in rep.get("commits") or [] if isinstance(c, str)],
            "cost_usd": data.get("total_cost_usd"),
        }
    return list(seen.values())


def claude_section(orch, since: datetime) -> dict | None:
    runs = claude_runs(orch, since)
    if not runs:
        return None
    lines = []
    for run in runs:
        bits = []
        if run["fixed"] or run["not_fixed"]:
            bits.append(f"{len(run['fixed'])} fixed")
            if run["not_fixed"]:
                nf = run["not_fixed"][0]
                blk = f" ({_one_line(nf['blocker'], 70)})" if nf.get("blocker") else ""
                bits.append(f"{len(run['not_fixed'])} not fixed{blk}")
        elif run["status"] == "failed":
            bits.append("failed")
        tail = f": {', '.join(bits)}" if bits else ""
        lines.append(f"**{run['project']}** — {run['title']}{tail}")
    done = sum(1 for r in runs if r["status"] == "completed")
    head = f"Claude finished {_plural(done, 'task')}" if done else f"{_plural(len(runs), 'Claude run')} failed"
    return {"title": "Claude finished", "lines": lines, "items": runs, "priority": 40, "source": "claude",
            "headline": head}


def attention_section(orch) -> dict | None:
    try:
        att = orch.attention.compute_all()
    except Exception as exc:
        log.error("attention failed: %r", exc)
        return None
    lines, items = [], []
    for pid, its in att.items():
        try:
            row = orch.db.project_row(pid)
            if row is not None and row["status"] in ("ARCHIVED", "COMPLETE"):
                continue
        except Exception:
            pass
        if not its:
            continue
        name = _project_name(orch, pid)
        first = its[0]
        more = f" (+{len(its) - 1} more)" if len(its) > 1 else ""
        lines.append(f"**{name}** — {_one_line(first.message, 120)}{more}")
        items.append({"project_id": pid, "project": name, "kinds": [i.kind for i in its]})
    if not lines:
        return None
    return {"title": "Needs you", "lines": lines, "items": items, "priority": 30, "source": "attention",
            "headline": f"{_plural(len(lines), 'project')} need{'s' if len(lines) == 1 else ''} you"}


def _fmt_reset(ts: Any) -> str:
    if not ts:
        return ""
    try:
        dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
        loc = dt.astimezone()
        today = common.local_now().date()
        if loc.date() == today:
            return f" · resets {loc:%H:%M}"
        return f" · resets {loc:%a %H:%M}"
    except Exception:
        return ""


async def usage_section(orch) -> dict | None:
    try:
        snap = await orch.claude_snapshot()
    except Exception as exc:
        log.error("usage snapshot failed: %r", exc)
        return None
    windows = list(getattr(snap, "windows", None) or [])
    if not windows:
        return None
    lines, items, warn = [], [], None
    for w in windows:
        pct = float(w.percent or 0)
        lines.append(f"{w.window}: **{pct:.0f}%** ({w.level}){_fmt_reset(w.resets_at)}")
        items.append({"window": w.window, "percent": round(pct, 1), "level": w.level})
        if w.level in ("high", "critical"):
            warn = f"Claude {w.window} at {pct:.0f}%"
    sec = {"title": "Claude usage", "lines": lines, "items": items, "priority": 90, "source": "usage"}
    if warn:
        sec["headline"] = warn
    return sec


# ------------------------------------------------------------------ composition
def _section_lines(sec: dict) -> list[str]:
    lines = [str(x) for x in (sec.get("lines") or []) if str(x).strip()]
    if not lines:
        for it in sec.get("items") or []:
            if isinstance(it, dict):
                txt = it.get("title") or it.get("text") or it.get("summary") or it.get("name")
                if txt:
                    lines.append(str(txt))
            elif it:
                lines.append(str(it))
    return lines


def render_section(sec: dict) -> str:
    lines = _section_lines(sec)
    out = [f"## {sec.get('title') or sec.get('source') or 'Section'}"]
    for ln in lines[:MAX_LINES]:
        ln = ln.strip()
        out.append(ln if ln.startswith(("- ", "* ", "> ")) else f"- {ln}")
    if len(lines) > MAX_LINES:
        out.append(f"- …and {len(lines) - MAX_LINES} more")
    if not lines:
        out.append("- Nothing today.")
    return "\n".join(out)


def headline_parts(sections: list[dict]) -> list[str]:
    """Short phrases for the notification ("3 meetings", "2 emails to reply"). Integrations opt in by setting
    `headline` on their section; TanayOS's own sections set one when they matter."""
    parts = []
    for s in sections:
        h = s.get("headline")
        if isinstance(h, str) and h.strip():
            parts.append(_one_line(h, 48))
    return parts


def notification_text(parts: list[str]) -> str:
    if not parts:
        return "Good morning — your briefing is ready"
    return "Good morning — " + ", ".join(parts[:4])


def default_since(orch) -> datetime:
    st = common.store(orch).state()
    last = st.get("last_daily_sent_at")
    try:
        dt = datetime.fromisoformat(last) if last else None
    except ValueError:
        dt = None
    cutoff = now() - timedelta(hours=72)
    if dt is not None and dt >= cutoff:
        return dt
    return now() - timedelta(hours=24)


async def _intro(orch, parts: list[str], sections: list[dict]) -> str:
    local = getattr(getattr(orch, "answerer", None), "local", None)
    if local is None or not hasattr(local, "chat"):
        return ""
    facts = "; ".join(parts) or "a quiet day"
    titles = ", ".join(s.get("title", "") for s in sections)
    prompt = (f"Write a warm, concrete 1–2 sentence good-morning intro for a student developer's daily briefing. "
              f"Facts: {facts}. Sections: {titles}. No greeting emoji, no lists, no made-up facts, max 40 words.")
    try:
        res = await asyncio.wait_for(
            local.chat([{"role": "user", "content": prompt}], num_predict=90, temperature=0.4),
            timeout=INTRO_TIMEOUT_S)
    except Exception as exc:
        log.info("briefing intro skipped: %r", exc)
        return ""
    text = " ".join((getattr(res, "text", "") or "").split()).strip().strip('"')
    return text[:320]


async def compose(orch, *, since: datetime | None = None, intro: bool | None = None,
                  settings: dict | None = None) -> dict[str, Any]:
    """Collect every section and render the briefing. Pure read: never posts or notifies."""
    from . import briefing_sections  # the package's collector (every integration except this one)

    settings = settings or common.store(orch).settings()
    daily = settings.get("daily") or {}
    toggles = daily.get("sections") or {}
    since = since or default_since(orch)

    sections: list[dict] = []
    try:
        sections.extend(await briefing_sections(orch))
    except Exception as exc:
        log.error("briefing_sections failed: %r", exc)
    for sec in (claude_section(orch, since), attention_section(orch), await usage_section(orch)):
        if sec:
            sections.append(sec)
    available = sorted({str(s.get("source") or "") for s in sections} | set(common.OWN_SECTIONS))
    sections = [s for s in sections if toggles.get(str(s.get("source")), True)]
    sections.sort(key=lambda s: (s.get("priority", 50), str(s.get("title", ""))))

    parts = headline_parts(sections)
    loc = common.local_now()
    title = f"Good morning — {loc:%A, %b} {loc.day}"
    use_intro = daily.get("intro", True) if intro is None else intro
    intro_text = await _intro(orch, parts, sections) if use_intro else ""

    md = [f"# {title}"]
    if intro_text:
        md.append(intro_text)
    if parts:
        md.append("**Today:** " + " · ".join(parts))
    if sections:
        md.extend(render_section(s) for s in sections)
    else:
        md.append("Nothing new since yesterday. Connect Calendar, Gmail or Todoist on the Integrations page "
                  "to fill this in.")
    return {
        "title": title,
        "markdown": "\n\n".join(md) + "\n",
        "intro": intro_text,
        "headline": parts,
        "notification": notification_text(parts),
        "sections": [{k: v for k, v in s.items() if k != "items"} | {"count": len(_section_lines(s))}
                     for s in sections],
        "available_sections": available,
        "since": since.isoformat(),
        "generated_at": now().isoformat(),
    }


async def send(orch, *, reason: str = "manual") -> dict[str, Any]:
    """Compose, post to the Inbox chat and send ONE notification. Records the day as sent."""
    st = common.store(orch)
    settings = st.settings()
    b = await compose(orch, settings=settings)
    msg = await common.post_inbox(orch, b["markdown"])
    notified = False
    if (settings.get("daily") or {}).get("notify", True):
        notified = common.notify(orch, "TanayOS", b["notification"], path="/chat")
    loc = common.local_now()
    st.set_state(last_daily_date=loc.date().isoformat(), last_daily_sent_at=now().isoformat(),
                 last_daily_reason=reason, last_daily_message_id=msg.id)
    return {"sent": True, "conversation_id": msg.conversation_id, "message_id": msg.id, "notified": notified,
            "notification": b["notification"], "briefing": b}
