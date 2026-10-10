"""briefing integration: the daily morning briefing + the weekly interview-oriented technical summary.

Schedule (start()): checks every minute in local time.
- Daily: once per local day on the first check at/after `daily.time` (default 08:00) — a Mac asleep at 8:00 gets it
  on wake. Posts markdown to the "Inbox" topic chat + ONE macOS notification.
- Weekly: `weekly.weekday`/`weekly.time` (default Sunday 18:00); catches up within 36 h after a missed slot. Writes
  data/summaries/<YYYY-Www>.md (+ index.json), posts a short notice to Inbox + a notification.

REST (prefix /api/integrations/briefing): see the router below. Plug-in contract: integrations/__init__.py.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from tanayos_core.models import ChatMessage

from . import briefing_common as common
from . import briefing_daily as daily
from . import briefing_weekly as weekly

log = logging.getLogger("tanayos.briefing")

router = APIRouter(prefix="/api/integrations/briefing", tags=["briefing"])
TICK_S = 60.0


def _orch(request: Request):
    orch = getattr(request.app.state, "orch", None)
    if orch is None:
        raise HTTPException(503, "orchestrator not ready")
    return orch


# ------------------------------------------------------------------ daily
@router.get("/today")
async def today(request: Request, intro: bool = False) -> dict[str, Any]:
    """Preview today's briefing (nothing is posted). `intro=1` also asks the local model for the 1–2 line intro."""
    orch = _orch(request)
    b = await daily.compose(orch, intro=intro)
    st = common.store(orch).state()
    loc = common.local_now()
    b["sent_today"] = st.get("last_daily_date") == loc.date().isoformat()
    b["last_sent_at"] = st.get("last_daily_sent_at")
    return b


@router.post("/send-now")
async def send_now(request: Request) -> dict[str, Any]:
    """Compose + post to the Inbox chat + one notification (counts as today's briefing)."""
    return await daily.send(_orch(request), reason="manual")


class SettingsPatch(BaseModel):
    daily: dict[str, Any] | None = None
    weekly: dict[str, Any] | None = None


def _settings_payload(orch) -> dict[str, Any]:
    st = common.store(orch)
    s = st.settings()
    state = st.state()
    loc = common.local_now()
    return {**s, "state": state, "timezone": str(loc.tzinfo), "own_sections": common.OWN_SECTIONS,
            "next_weekly_slot": (common.weekly_slot(loc, s) + timedelta(days=7)).isoformat()}


@router.get("/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    return _settings_payload(_orch(request))


@router.put("/settings")
@router.patch("/settings")
async def put_settings(body: SettingsPatch, request: Request) -> dict[str, Any]:
    orch = _orch(request)
    try:
        common.store(orch).update_settings(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _settings_payload(orch)


# ------------------------------------------------------------------ weekly
@router.get("/weekly")
async def weekly_list(request: Request) -> dict[str, Any]:
    """{summaries: index entries newest first, status: generation job, current_week}"""
    orch = _orch(request)
    return {"summaries": weekly.load_index(orch), "status": weekly.JOB.status, "current_week": weekly.current_week()}


@router.get("/weekly/status")
async def weekly_status() -> dict[str, Any]:
    return weekly.JOB.status


@router.get("/weekly/facts")
async def weekly_facts(request: Request, week: str | None = None) -> dict[str, Any]:
    """The raw facts + the exact prompt that would be sent (debugging / transparency; no model call)."""
    orch = _orch(request)
    w = week or weekly.current_week()
    try:
        start, end = common.week_bounds(w)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    facts = await weekly.gather(orch, start, min(end, common.local_now()))
    prompt = weekly.build_prompt(facts, w)
    return {"week": w, "facts": facts, "prompt": prompt, "prompt_chars": len(prompt)}


class GenerateBody(BaseModel):
    week: str | None = None
    wait: bool = False


@router.post("/weekly/generate")
async def weekly_generate(request: Request, body: GenerateBody | None = None):
    """Regenerate a week's summary (default: the current week). Runs in the background unless `wait`; 409 when one
    is already running."""
    orch = _orch(request)
    body = body or GenerateBody()
    w = body.week or weekly.current_week()
    try:
        common.week_bounds(w)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.wait:
        if weekly.JOB.lock.locked():
            raise HTTPException(409, "a weekly summary is already being written")
        return await weekly.generate(orch, w, reason="manual")
    if not weekly.start_background(orch, w, reason="manual"):
        raise HTTPException(409, "a weekly summary is already being written")
    return {"started": True, "status": weekly.JOB.status}


@router.get("/weekly/{week}")
async def weekly_get(week: str, request: Request) -> dict[str, Any]:
    s = weekly.read_summary(_orch(request), week)
    if s is None:
        raise HTTPException(404, f"no summary for {week}")
    return s


# ------------------------------------------------------------------ schedule
async def tick(orch) -> dict[str, Any]:
    """One scheduler check (exposed for tests)."""
    st = common.store(orch)
    s, state = st.settings(), st.state()
    loc = common.local_now()
    did: dict[str, Any] = {}
    if common.daily_due(loc, s, state):
        try:
            await daily.send(orch, reason="schedule")
            did["daily"] = True
        except Exception:
            log.exception("daily briefing failed")
            # don't retry every minute on a persistent failure
            st.set_state(last_daily_date=loc.date().isoformat(), last_daily_error=True)
    wk = common.weekly_due(loc, s, state)
    if wk and not weekly.JOB.lock.locked():
        st.set_state(last_weekly_week=wk)  # claimed up front: a crash mid-run doesn't loop
        weekly.start_background(orch, wk, reason="schedule")
        did["weekly"] = wk
    return did


async def start(orch) -> None:
    await asyncio.sleep(20)  # let the orchestrator + other integrations settle first
    while True:
        try:
            await tick(orch)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("briefing scheduler tick failed")
        await asyncio.sleep(TICK_S)


# ------------------------------------------------------------------ chat
_BRIEF = re.compile(r"^\s*(please\s+)?(brief me|(give me |show me |what'?s )?(my |the |today'?s )?(morning |daily )?briefing)\b"
                    r"|\bbrief me\b", re.I)
_WEEK_FACTS = re.compile(r"\bwhat (did|have) i (do|done|build|built|ship|shipped|work(ed)? on|accomplish(ed)?) "
                         r"(this|last|the past) week\b", re.I)
_WEEK_SUMMARY = re.compile(r"\b(weekly|week'?s?) (technical )?summary\b|\bsummar(y|ize|ise) (of )?my week\b|"
                           r"\bweek in review\b", re.I)
_EXPLAIN = re.compile(r"\bhow (would|do|should|can|could) i (explain|describe|pitch|talk about|present) (.+?)"
                      r"\s+(in|for|during|to) (an? |my )?(interview|interviewer|recruiter)s?\b", re.I)


def _reply(req, content: str, **kw) -> ChatMessage:
    kw.setdefault("provider", "system")
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, **kw)


def _resolve_project(orch, phrase: str):
    w = re.sub(r"^(the|my|our)\s+", "", phrase.strip().strip("?.!\"'`").lower())
    w = re.sub(r"\s+(project|repo|app|codebase)$", "", w)
    cfg = orch.resolve_project(w)
    if cfg is not None:
        return cfg
    for c in orch.project_configs():  # "explain racing ai's dashboard" → any id/name/alias inside the phrase
        names = [c.id, c.name, *c.aliases]
        if any(re.search(rf"\b{re.escape(n.lower())}\b", w) for n in names if n):
            return c
    return None


def _facts_digest(facts: dict) -> str:
    lines = []
    for p in facts["projects"]:
        if not p["active"]:
            continue
        t = p["totals"]
        bits = []
        if t["commits"]:
            bits.append(f"{t['commits']} commits (+{t['insertions']}/−{t['deletions']})")
        if t["runs"]:
            bits.append(f"{t['runs']} Claude runs, {t['fixed']} fixed")
        if p["external"]:
            bits.append(f"{len(p['external'])} PRs/deploys")
        if p["edited_files"] and not p["git"]:
            bits.append(f"{len(p['edited_files'])} files edited")
        top = [c["subject"] for c in p["commits"][:3]] or [r["title"] for r in p["runs"][:3]]
        lines.append(f"- **{p['name']}** — {', '.join(bits) or 'notes in chat'}"
                     + ("".join(f"\n  - {x}" for x in top) if top else ""))
    return "\n".join(lines) or "- No commits, Claude runs or deploys recorded yet this week."


async def handle_chat(orch, req, decision):
    msg = (getattr(req, "message", "") or "").strip()
    if not msg or len(msg) > 300:
        return None
    m = _EXPLAIN.search(msg)
    if m:
        cfg = _resolve_project(orch, m.group(3))
        if cfg is None:
            names = ", ".join(c.name for c in orch.project_configs())
            return _reply(req, f"Which project? I know: {names}.")
        text, provider = await weekly.explain_project(orch, cfg)
        return _reply(req, f"**How I'd explain {cfg.name} in an interview**\n\n{text}",
                      provider=provider if provider != "stored" else "system")
    if _WEEK_SUMMARY.search(msg):
        w = weekly.current_week()
        s = weekly.read_summary(orch, w)
        idx = weekly.load_index(orch)
        loc = common.local_now()
        prev = common.iso_week((loc - timedelta(days=7)).date())
        if s is None and loc.weekday() <= 1 and idx and idx[0]["week"] == prev:
            s = weekly.read_summary(orch, prev)  # early in the week, "my weekly summary" means last week's
        if s is None:
            last = weekly.read_summary(orch, idx[0]["week"]) if idx else None
            started = weekly.start_background(orch, w, reason="chat")
            note = ("I'm writing this week's interview-ready summary now (Claude, no tools) — it'll land in your "
                    "Inbox chat and on the Summary page in a few minutes."
                    if started else "This week's summary is already being written — it'll land in your Inbox chat.")
            if last is not None:
                return _reply(req, f"{note}\n\nMeanwhile, here's the most recent one ({last['title']}):\n\n"
                                   f"{last['markdown']}")
            return _reply(req, note)
        return _reply(req, s["markdown"])
    if _WEEK_FACTS.search(msg):
        last_week = re.search(r"\blast week\b", msg, re.I) is not None
        loc = common.local_now()
        w = common.iso_week((loc - timedelta(days=7)).date()) if last_week else weekly.current_week()
        start, end = common.week_bounds(w)
        facts = await weekly.gather(orch, start, min(end, loc))
        t = facts["totals"]
        head = (f"**{weekly.week_title(w)}** — {t['projects']} active projects, {t['commits']} commits, "
                f"{t['runs']} Claude runs.")
        stored = weekly.read_summary(orch, w)
        tail = (f"\n\nThe full interview-ready write-up is on the Summary page ({stored['title']})."
                if stored else "")
        return _reply(req, f"{head}\n\n{_facts_digest(facts)}{tail}",
                      suggested_command=None if stored else "give me my weekly summary",
                      suggested_label=None if stored else "Write the interview summary")
    if _BRIEF.search(msg):
        b = await daily.compose(orch, intro=False)
        return _reply(req, b["markdown"])
    return None


# ------------------------------------------------------------------ doctor
def doctor(orch) -> list[dict]:
    out = []
    s = common.store(orch).settings()
    d, w = s["daily"], s["weekly"]
    out.append({"name": "Daily briefing schedule", "ok": True,
                "detail": f"{'on' if d['enabled'] else 'off'} at {d['time']} local"})
    out.append({"name": "Weekly summary schedule", "ok": True,
                "detail": f"{'on' if w['enabled'] else 'off'}, weekday {w['weekday']} at {w['time']}, writer {w['writer']}"})
    from .briefing_writers import _claude_bin

    cb = _claude_bin(orch)
    out.append({"name": "Claude CLI for weekly summary", "ok": cb is not None,
                "detail": cb or "not found — the summary falls back to Gemini / local qwen",
                **({} if cb else {"fix": "Install Claude Code or set CLAUDE_BIN in .env"})})
    return out
