"""Calendar chat: claims calendar questions/commands, answers reads directly, turns writes into proposals the user
confirms with a button (`suggested_command = "/calendar-confirm <id>"`).

Parsing is regex-first (google_timeparse); the local model (orch.answerer.local.classify, Ollama structured output)
is only asked when a write command's times can't be read deterministically."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from tanayos_core.models import ChatMessage

from . import google_auth as auth
from . import google_calendar as cal
from . import google_timeparse as tp

log = logging.getLogger("tanayos.google.chat")

CONFIRM_RE = re.compile(r"^\s*/calendar[-_ ](confirm|cancel)\s+(\S+)", re.I)

# never claim these: other integrations own them (todoist, school deadlines, gmail)
NOT_OURS = re.compile(r"\b(todo|to-do|todoist|task|tasks|remind(er)?s?|due|homework|hw|assignments?|deadlines?|"
                      r"emails?|inbox|gmail|grade|gradescope|brightspace|deploy|vercel)\b", re.I)
DAY_WORD = r"(today|tonight|tomorrow|tmrw|this week|next week|my week|the week|weekend|monday|tuesday|wednesday|" \
           r"thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thurs|fri|sat|sun)"
# "fix the calendar view", "add an events page" — coding requests about calendar UIs, not calendar commands
CODE_RE = re.compile(r"\b(bug|fix|component|code|implement|feature|refactor|endpoint|repo|commit|css|ui|ux|page|view|"
                     r"screen|button|function|tests?|api|frontend|backend|integration|changes|staging|branch|github|"
                     r"main|production|prod|server|pr)\b", re.I)
CAL_WORD = re.compile(r"\b(calendar|cal|agenda|schedule|meetings?|events?|appointments?|gcal)\b", re.I)

MOVE_RE = re.compile(r"\b(move|reschedule|push|shift|bump|pull)\b", re.I)
DELETE_RE = re.compile(r"\b(cancel|delete|remove|clear|drop)\b", re.I)
FIND_RE = re.compile(r"\bfind\b.*\b(time|slot|\d+(\.\d+)?\s*(h|hours?|hrs?|min|mins|minutes?)|an? hour|"
                     r"(one|two|three|four|five|half an?)\s+(hours?|minutes?))\b|\bwhen (can|could|should) i\b", re.I)
BLOCK_RE = re.compile(r"\b(block( off| out)?|hold|reserve)\b", re.I)
CREATE_RE = re.compile(r"\b(add|put|schedule|book|create|set up|make)\b", re.I)
FREE_RE = re.compile(r"\b(am i|are we|is \w+) (free|busy|available|open)\b|\bwhen am i (free|available|busy)\b|"
                     r"\bfree (time|slots?|blocks?)\b|\bhow busy\b", re.I)
AGENDA_RE = re.compile(
    r"\bwhat('?s| is| do i have| have i got| does)\b.*\b(" + DAY_WORD[1:-1] + r"|on my plate|next|coming up|look like)\b|"
    r"\b(my|the) (day|week|morning|afternoon|evening|weekend) look like\b|"
    r"\b(show|list|check|open)\b.*\b(calendar|agenda|schedule|events|meetings)\b|"
    r"\b(any|anything) (meetings?|events?|plans|on)\b|\bwhat'?s next\b|\bnext (meeting|event|class)\b|"
    r"\b(calendar|agenda|schedule)\b.*\b" + DAY_WORD + r"\b|\b" + DAY_WORD + r"'?s? (calendar|agenda|schedule)\b",
    re.I)


def classify(text: str) -> str | None:
    """"confirm" | "move" | "delete" | "find" | "block" | "free" | "agenda" | None (decline fast)."""
    t = text.strip()
    if CONFIRM_RE.match(t):
        return "confirm"
    if t.startswith("/"):
        return None
    if NOT_OURS.search(t) and not CAL_WORD.search(t):
        return None
    if CODE_RE.search(t) and not re.search(r"\b(my|on my|to my) (calendar|cal|schedule|agenda)\b", t, re.I):
        return None
    times = tp.find_times(t)
    has_when = bool(times or tp.parse_time_range(t) or tp.parse_day_range(t))
    if MOVE_RE.search(t) and re.search(r"\b(my|the|it)\b", t, re.I) and (
            times or tp.parse_day_range(t) or tp.parse_duration(t)
            or re.search(r"\b(meeting|event|call|class|appointment)\b", t, re.I)):
        return "move"
    if DELETE_RE.search(t) and re.search(r"\b(my|the)\b", t, re.I) and (
            times or tp.parse_day_range(t) or re.search(r"\b(meeting|event|call|appointment|calendar)\b", t, re.I)):
        return "delete"
    if FIND_RE.search(t):
        return "find"
    if BLOCK_RE.search(t) and (has_when or tp.parse_duration(t) or re.search(r"\btime\b", t, re.I)):
        return "block"
    if CREATE_RE.search(t) and (re.search(r"\b(to|on|in)( my)? (calendar|cal|gcal)\b", t, re.I)
                                or (re.search(r"\b(schedule|book)\b", t, re.I) and has_when)):
        return "block"
    if FREE_RE.search(t):
        return "free"
    if AGENDA_RE.search(t) or (CAL_WORD.search(t) and re.search(r"\b(my|what|show)\b", t, re.I)):
        return "agenda"
    return None


# ------------------------------------------------------------------ reply helpers

def _msg(req, content: str, decision=None, **kw: Any) -> ChatMessage:
    return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content,
                       provider="system", route=decision, **kw)


def _short(s: str, n: int = 48) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _proposal_reply(req, decision, p: dict, lead: str = "") -> ChatMessage:
    body = (lead + "\n\n" if lead else "") + p["preview"] + \
        f"\n\nNothing changes until you confirm. (`/calendar-cancel {p['id']}` to drop it.)"
    return _msg(req, body, decision, suggested_command=f"/calendar-confirm {p['id']}",
                suggested_label=f"Confirm: {_short(p['summary'])}")


def _work_hours() -> tuple[float, float]:
    s = cal.get_settings()
    return float(s["work_start"]), float(s["work_end"])


# ------------------------------------------------------------------ entry

async def handle_chat(orch, req, decision) -> ChatMessage | None:
    text = (req.message or "").strip()
    kind = classify(text)
    if kind is None:
        return None
    if kind == "confirm":
        m = CONFIRM_RE.match(text)
        return await _confirm(req, decision, m.group(1).lower(), m.group(2))  # type: ignore[union-attr]
    if not cal.calendar_accounts():
        if kind in ("free", "agenda") and not CAL_WORD.search(text) and not re.search(r"\bmy (day|week)\b", text, re.I):
            return None  # e.g. "what's next" with no calendar connected: let the answerer have it
        return _msg(req, "Google Calendar isn't connected yet. Open **Integrations → Google** to add your account "
                         "(tick Calendar), then ask again.", decision)
    try:
        if kind == "agenda":
            return await _agenda(req, decision, text)
        if kind == "free":
            return await _free(req, decision, text)
        if kind == "find":
            return await _find(orch, req, decision, text, propose=True)
        if kind == "block":
            return await _block(orch, req, decision, text)
        if kind == "move":
            return await _move(orch, req, decision, text)
        if kind == "delete":
            return await _delete(req, decision, text)
    except (cal.CalendarError, auth.GoogleAuthError) as exc:
        return _msg(req, f"Calendar: {exc}", decision)
    return None


async def _confirm(req, decision, verb: str, pid: str) -> ChatMessage:
    try:
        if verb == "cancel":
            p = cal.cancel(pid)
            return _msg(req, f"Dropped — nothing changed. ({p['summary']})", decision)
        p = await cal.confirm(pid)
    except KeyError:
        return _msg(req, f"I don't have a pending calendar change `{pid}`.", decision)
    except (cal.CalendarError, auth.GoogleAuthError) as exc:
        return _msg(req, f"Couldn't apply it: {exc}", decision)
    verb_done = {"create": "Added", "update": "Updated", "delete": "Deleted"}[p["action"]]
    link = (p.get("result") or {}).get("html_link")
    return _msg(req, f"{verb_done}: {p['preview'].split('—', 1)[-1].strip()}" + (f" · [open]({link})" if link else ""),
                decision)


# ------------------------------------------------------------------ reads

async def _agenda(req, decision, text: str) -> ChatMessage:
    now = tp.now()
    if re.search(r"\bwhat'?s next\b|\bnext (meeting|event|class)\b|\bcoming up\b", text, re.I) \
            and not tp.parse_day_range(text):
        data = await cal.list_events(now, now + timedelta(days=7))
        nxt = [e for e in data["events"] if not e["all_day"] and tp.parse_iso(e["end"]) > now]
        if not nxt:
            return _msg(req, "Nothing on your calendar in the next 7 days.", decision)
        e = nxt[0]
        s = tp.parse_iso(e["start"])
        when = "now" if s <= now else f"{tp.fmt_day(s.date())} {tp.fmt_time(s)}"
        mins = int((s - now).total_seconds() // 60)
        soon = f" (in {tp.fmt_minutes(mins)})" if 0 < mins < 24 * 60 else ""
        return _msg(req, f"Next up: **{e['title']}** — {when}{soon}\n\n{cal.event_line(e)}", decision)
    rng = tp.parse_day_range(text, now)
    if rng is None:
        rng = tp.DayRange(now.date(), now.date() + timedelta(days=1), "today")
    data = await cal.list_events(tp.at(rng.start), tp.at(rng.end))
    events = data["events"]
    multi = len({e["calendar_key"] for e in events}) > 1
    head_label = rng.label if rng.label in ("today", "tomorrow", "this week", "next week", "this weekend") \
        else rng.label
    if not events:
        body = f"Your calendar is clear {head_label if head_label.startswith(('this', 'next')) else 'for ' + head_label}."
        if rng.days == 1 and rng.label == "today":
            body = "Nothing on your calendar today."
    else:
        busy = cal.busy_intervals(events)
        total = sum(((e - s).total_seconds() for s, e in busy), 0.0) / 3600
        title = {"today": "Today", "tomorrow": "Tomorrow"}.get(rng.label, rng.label[:1].upper() + rng.label[1:])
        body = f"### {title}\n" + cal.agenda_markdown(events, rng.start, rng.end, multi_calendar=multi)
        timed = [e for e in events if not e["all_day"]]
        body += f"\n\n{len(timed)} event{'s' if len(timed) != 1 else ''}, ~{total:.1f}h busy."
    body += _errors_note(data)
    return _msg(req, body, decision)


def _errors_note(data: dict) -> str:
    if not data.get("errors"):
        return ""
    accts = sorted({e.get("account", "?") for e in data["errors"]})
    return f"\n\n_Couldn't read {', '.join(accts)} — check Integrations → Google._"


async def _free(req, decision, text: str) -> ChatMessage:
    now = tp.now()
    ws, we = _work_hours()
    rng = tp.parse_day_range(text, now) or tp.DayRange(now.date(), now.date() + timedelta(days=1), "today")
    data = await cal.list_events(tp.at(rng.start), tp.at(rng.end))
    busy = cal.busy_intervals(data["events"])
    times = tp.find_times(text)
    if times and rng.days == 1:
        t = tp.default_meridiem(times[0][0])
        s = t.on(rng.start)
        dur = timedelta(minutes=tp.parse_duration(text) or 30)
        clash = [e for e in data["events"] if e["busy"] and tp.parse_iso(e["start"]) < s + dur
                 and tp.parse_iso(e["end"]) > s]
        when = f"{tp.fmt_day(rng.start)} at {tp.fmt_time(s)}"
        if not clash:
            return _msg(req, f"Yes — you're free {when}.", decision)
        return _msg(req, f"No — {when} you have:\n" + "\n".join(cal.event_line(e) for e in clash), decision)
    blocks = cal.free_blocks(busy, tp.at(rng.start), tp.at(rng.end), work_start=ws, work_end=we, now=now)
    if not blocks:
        return _msg(req, f"No free time {rng.label} within your working hours ({_hours(ws)}–{_hours(we)}).", decision)
    lines, cur = [], None
    for s, e in blocks:
        if rng.days > 1 and s.date() != cur:
            cur = s.date()
            lines.append(f"\n**{tp.fmt_day(cur)}**")
        lines.append(f"- {tp.fmt_range(s, e)} ({tp.fmt_minutes(int((e - s).total_seconds() // 60))})")
    return _msg(req, f"Free {rng.label} (working hours {_hours(ws)}–{_hours(we)}):\n" + "\n".join(lines).strip()
                + _errors_note(data), decision)


def _hours(h: float) -> str:
    hh, mm = int(h), int(round((h - int(h)) * 60))
    return tp.fmt_time(tp.at(date.today(), hh % 24, mm)) if hh < 24 else "midnight"


# ------------------------------------------------------------------ writes

_FILLER = re.compile(
    r"\b(please|can you|could you|for me|on my calendar|to my calendar|in my calendar|my calendar|calendar|"
    r"block( off| out)?|hold|reserve|schedule|book|add|put|create|set up|make|find|some|time|slot|an? |"
    r"(\d+(\.\d+)?|one|two|three|four|five|half an?|an?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b(\s+and\s+a\s+half)?|"
    r"between .*|from .*|after .*|before .*|at .*|on (?=" + DAY_WORD[1:-1] + r")|" + DAY_WORD[1:-1] + r"|"
    r"next|this|in the (morning|afternoon|evening)|morning|afternoon|evening|tonight|i|me|to|work on)\b", re.I)


def _title(text: str, fallback: str) -> str:
    m = re.search(r"\b(?:for|called|titled|named)\s+[\"“']?(.+?)[\"”']?(?=\s+(?:on|at|from|between|tomorrow|today|"
                  r"tonight|this|next|before|after|in the|" + DAY_WORD[1:-1] + r")\b|[?.!]*$)", text, re.I)
    if m:
        cand = m.group(1).strip(" .?!,")
        cand = re.sub(r"^(?:\d+(?:\.\d+)?|an?|one|two|three)\s*(hours?|hrs?|minutes?|mins?)\s*(of\s+)?", "", cand,
                      flags=re.I).strip()
        if cand and not re.fullmatch(r"(it|that|this|me|the|a|an)", cand, re.I):
            return _cap(cand)
    m = re.search(r"[\"“'](.+?)[\"”']", text)
    if m:
        return m.group(1).strip()
    rest = _FILLER.sub(" ", text)
    rest = re.sub(r"\b\d{1,2}(:\d{2})?\s*(am|pm)?\b|[-–—?.!,]", " ", rest, flags=re.I)
    rest = re.sub(r"\s+", " ", rest).strip()
    rest = re.sub(r"^(for|with)\s+", "", rest, flags=re.I)
    return _cap(rest) if len(rest) >= 2 else fallback


def _cap(s: str) -> str:
    s = re.sub(r"^(a|an|the|some)\s+", "", s.strip(), flags=re.I)[:80]
    return s[:1].upper() + s[1:]


def _window(text: str, d: date, ws: float, we: float) -> tuple[float, float]:
    """Narrow the working-hours window by "morning/afternoon/evening", "after 5", "before noon"."""
    t = text.lower()
    if "morning" in t:
        ws, we = ws, min(we, 12)
    elif "afternoon" in t:
        ws, we = max(ws, 12), min(we, 17)
    elif "evening" in t or "tonight" in t:
        ws, we = max(ws, 17), we
    m = re.search(r"\bafter\s+(\S+(?:\s*(?:am|pm))?)", t)
    if m:
        ct = tp.parse_time_token(m.group(1).strip())
        if ct:
            ws = max(ws, tp.default_meridiem(ct).hour + ct.minute / 60)
    m = re.search(r"\bbefore\s+(\S+(?:\s*(?:am|pm))?)", t)
    if m:
        ct = tp.parse_time_token(m.group(1).strip())
        if ct:
            we = min(we, tp.default_meridiem(ct).hour + ct.minute / 60)
    rng = tp.parse_time_range(t) if re.search(r"\bbetween\b", t) else None
    if rng:
        ws, we = rng[0].hour + rng[0].minute / 60, rng[1].hour + rng[1].minute / 60
    return ws, we


async def _find(orch, req, decision, text: str, *, propose: bool, minutes: int | None = None) -> ChatMessage:
    now = tp.now()
    ws, we = _work_hours()
    minutes = minutes or tp.parse_duration(text) or 60
    rng = tp.parse_day_range(text, now)
    if rng is None:
        # today if there's still room, else the next 7 days
        rng = tp.DayRange(now.date(), now.date() + timedelta(days=7), "the next 7 days")
    ws, we = _window(text, rng.start, ws, we)
    data = await cal.list_events(tp.at(rng.start), tp.at(rng.end))
    busy = cal.busy_intervals(data["events"])
    slots = cal.find_slots(busy, minutes=minutes, start=tp.at(rng.start), end=tp.at(rng.end), work_start=ws,
                           work_end=we, now=now, max_slots=4)
    title = _title(text, "Focus time")
    if not slots:
        blocks = cal.free_blocks(busy, tp.at(rng.start), tp.at(rng.end), work_start=ws, work_end=we, now=now)
        biggest = max(blocks, key=lambda b: b[1] - b[0], default=None)
        tip = f" Your longest free block is {tp.fmt_day(biggest[0].date())} {tp.fmt_range(*biggest)}." if biggest else ""
        return _msg(req, f"I couldn't find {tp.fmt_minutes(minutes)} free {rng.label} between "
                         f"{_hours(ws)} and {_hours(we)}.{tip}" + _errors_note(data), decision)
    opts = "\n".join(f"{i + 1}. {tp.fmt_day(s.date())} {tp.fmt_range(s, e)}" for i, (s, e) in enumerate(slots))
    lead = f"Free {tp.fmt_minutes(minutes)} for **{title}** {rng.label}:\n{opts}"
    if not propose:
        return _msg(req, lead, decision)
    s, e = slots[0]
    p = await cal.propose("create", event={"title": title, "start": s.isoformat(), "end": e.isoformat()},
                          source="chat")
    lead += "\n\nI'll hold option 1."
    if len(slots) > 1:
        lead += f" For another, say e.g. “block {tp.fmt_range(*slots[1])} {_day_phrase(slots[1][0].date())} for {title}”."
    return _proposal_reply(req, decision, p, lead)


def _day_phrase(d: date) -> str:
    label = tp.fmt_day(d)
    return label.lower() if label in ("Today", "Tomorrow") else f"on {label}"


async def _block(orch, req, decision, text: str) -> ChatMessage:
    now = tp.now()
    rng = tp.parse_day_range(text, now)
    trange = tp.parse_time_range(text)
    times = tp.find_times(text)
    dur = tp.parse_duration(text)
    title = _title(text, "Busy")
    if trange is None and not times:
        if dur or re.search(r"\btime\b", text, re.I):
            return await _find(orch, req, decision, text, propose=True, minutes=dur or 60)
        parsed = await _llm_parse(orch, text, now)
        if not parsed or not parsed.get("start"):
            return _msg(req, "When should I put it? Try e.g. “block 3–5pm tomorrow for Pantheon”.", decision)
        return await _propose_from_llm(req, decision, parsed, title)
    d = rng.start if rng and rng.days == 1 else now.date()
    if trange:
        s, e = trange[0].on(d), trange[1].on(d)
    else:
        s = tp.default_meridiem(times[0][0]).on(d)
        e = s + timedelta(minutes=dur or 60)
    if rng is None and e <= now:  # "block 9-10am" said in the evening means tomorrow
        s, e = s + timedelta(days=1), e + timedelta(days=1)
    p = await cal.propose("create", event={"title": title, "start": s.isoformat(), "end": e.isoformat()},
                          source="chat")
    clash = await _clashes(s, e)
    return _proposal_reply(req, decision, p, clash)


async def _clashes(s: datetime, e: datetime, ignore: str | None = None) -> str:
    data = await cal.list_events(tp.at(s.date()), tp.at(e.date() + timedelta(days=1)))
    hits = [x for x in data["events"] if x["busy"] and x["id"] != ignore
            and tp.parse_iso(x["start"]) < e and tp.parse_iso(x["end"]) > s]
    if not hits:
        return ""
    return "⚠️ Overlaps:\n" + "\n".join(cal.event_line(x) for x in hits)


def _match_event(events: list[dict], text: str, at: tp.ClockTime | None) -> list[dict]:
    timed = [e for e in events if not e["all_day"]]
    if at is not None:
        hits = []
        for e in timed:
            s = tp.parse_iso(e["start"])
            h = s.hour if at.explicit else (s.hour % 12)
            want = at.hour if at.explicit else at.hour % 12
            if h == want and s.minute == at.minute:
                hits.append(e)
        if hits:
            return hits
    words = [w for w in re.findall(r"[a-z0-9]{3,}", text.lower())
             if w not in {"move", "reschedule", "push", "shift", "bump", "cancel", "delete", "remove", "clear", "drop",
                          "the", "my", "meeting", "event", "call", "appointment", "today", "tomorrow", "from", "with",
                          "calendar", "and", "back", "later", "earlier", "hour", "hours", "minutes", "mins", "instead",
                          "please", "this", "next", "week", "pm", "am", "noon", "until", "till", "for"}
             and w not in tp.WEEKDAYS]
    if words:
        scored = [(sum(w in e["title"].lower() for w in words), e) for e in events]
        best = max((s for s, _ in scored), default=0)
        if best:
            return [e for s, e in scored if s == best]
    return []


async def _move(orch, req, decision, text: str) -> ChatMessage:
    now = tp.now()
    parts = re.split(r"\s+(?:to|until|till)\s+", text, maxsplit=1, flags=re.I)
    src, dst = parts[0], (parts[1] if len(parts) > 1 else "")
    src_times = tp.find_times(src)
    src_t = src_times[0][0] if src_times else None
    src_rng = tp.parse_day_range(src, now)
    if src_rng is None:
        src_rng = tp.DayRange(now.date(), now.date() + timedelta(days=1 if src_t else 7), "today")
    data = await cal.list_events(tp.at(src_rng.start), tp.at(src_rng.end))
    cands = _match_event(data["events"], src, src_t)
    if not cands and src_t is not None and src_rng.label == "today":  # "my 3pm" might mean tomorrow's
        data = await cal.list_events(tp.at(now.date() + timedelta(days=1)), tp.at(now.date() + timedelta(days=2)))
        cands = _match_event(data["events"], src, src_t)
    if not cands:
        what = f"at {tp.fmt_time(tp.default_meridiem(src_t).on(src_rng.start))}" if src_t else "matching that"
        return _msg(req, f"I don't see an event {what} {src_rng.label}.", decision)
    writable = [e for e in cands if e["writable"]]
    if not writable:
        return _msg(req, f"“{cands[0]['title']}” is on a read-only calendar ({cands[0]['calendar']}).", decision)
    if len(writable) > 1:
        return _msg(req, "Which one?\n" + "\n".join(cal.event_line(e) for e in writable[:6])
                    + "\n\nSay it with the title, e.g. “move <title> to 5”.", decision)
    ev = writable[0]
    s0, e0 = tp.parse_iso(ev["start"]), tp.parse_iso(ev["end"])
    dur = e0 - s0
    shift = re.search(r"\b(back|later|forward|earlier|up)\b.*?\b(by\s+)?(an? hour|\d+(\.\d+)?\s*(h|hours?|hrs?|m|min|mins|"
                      r"minutes?)|half an hour)", text, re.I)
    new_s = None
    if shift and not tp.find_times(dst):
        mins = tp.parse_duration(shift.group(0)) or 60
        sign = -1 if shift.group(1).lower() in ("earlier", "up") else 1
        new_s = s0 + sign * timedelta(minutes=mins)
    else:
        dst_rng = tp.parse_day_range(dst, now) if dst else None
        dst_times = tp.find_times(dst) or ([(t, 0, 0) for t in [tp.parse_time_token(dst.strip(" ?.!"))] if t]
                                          if dst else [])
        d = dst_rng.start if dst_rng and dst_rng.days == 1 else s0.date()
        if dst_times:
            t = tp.near(dst_times[0][0], s0.hour)
            new_s = t.on(d)
        elif dst_rng:
            new_s = tp.at(d, s0.hour, s0.minute)
    if new_s is None:
        parsed = await _llm_parse(orch, text, now)
        if parsed and parsed.get("start"):
            try:
                new_s = tp.parse_iso(f"{parsed.get('date') or s0.date().isoformat()}T{parsed['start']}")
            except ValueError:
                new_s = None
    if new_s is None:
        return _msg(req, f"Move **{ev['title']}** to when? e.g. “move my {tp.fmt_time(s0).replace(' ', '').lower()} "
                         f"to 5pm” or “… to friday”.", decision)
    new_e = new_s + dur
    p = await cal.propose("update", account=ev["account"], calendar_id=ev["calendar_id"], event_id=ev["id"],
                          event={"start": new_s.isoformat(), "end": new_e.isoformat()}, source="chat")
    return _proposal_reply(req, decision, p, await _clashes(new_s, new_e, ignore=ev["id"]))


async def _delete(req, decision, text: str) -> ChatMessage:
    now = tp.now()
    times = tp.find_times(text)
    t = times[0][0] if times else None
    rng = tp.parse_day_range(text, now) or tp.DayRange(now.date(), now.date() + timedelta(days=1 if t else 14),
                                                       "today" if t else "in the next 2 weeks")
    data = await cal.list_events(tp.at(rng.start), tp.at(rng.end))
    cands = [e for e in _match_event(data["events"], text, t) if tp.parse_iso(e["end"]) > now - timedelta(hours=12)]
    if not cands:
        return _msg(req, f"I couldn't find that event {rng.label}.", decision)
    writable = [e for e in cands if e["writable"]]
    if not writable:
        return _msg(req, f"“{cands[0]['title']}” is on a read-only calendar ({cands[0]['calendar']}).", decision)
    if len(writable) > 1:
        return _msg(req, "Which one?\n" + "\n".join(cal.event_line(e) for e in writable[:6]), decision)
    ev = writable[0]
    p = await cal.propose("delete", account=ev["account"], calendar_id=ev["calendar_id"], event_id=ev["id"],
                          source="chat")
    return _proposal_reply(req, decision, p)


# ------------------------------------------------------------------ local model fallback

LLM_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["create", "move", "delete", "none"]},
        "title": {"type": "string"},
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "start": {"type": "string", "description": "HH:MM 24h"},
        "end": {"type": "string", "description": "HH:MM 24h"},
        "duration_minutes": {"type": "integer"},
    },
    "required": ["action"],
}


async def _llm_parse(orch, text: str, now: datetime) -> dict | None:
    local = getattr(getattr(orch, "answerer", None), "local", None)
    classify_fn = getattr(local, "classify", None)
    if classify_fn is None:
        return None
    system = ("Extract a calendar command. Today is " + now.strftime("%A %Y-%m-%d %H:%M") +
              " local time. Resolve relative dates. Times are 24h HH:MM. Use action none if unsure.")
    try:
        out = await asyncio.wait_for(classify_fn(text, LLM_SCHEMA, system=system), timeout=25)
    except Exception as exc:
        log.info("local model parse failed: %r", exc)
        return None
    if not isinstance(out, dict) or out.get("action") in (None, "none"):
        return None
    if out.get("start") and not re.fullmatch(r"\d{1,2}:\d{2}", str(out["start"])):
        return None
    return out


async def _propose_from_llm(req, decision, parsed: dict, title: str) -> ChatMessage:
    d = parsed.get("date") or tp.now().date().isoformat()
    try:
        s = tp.parse_iso(f"{d}T{parsed['start']}")
        if parsed.get("end") and re.fullmatch(r"\d{1,2}:\d{2}", str(parsed["end"])):
            e = tp.parse_iso(f"{d}T{parsed['end']}")
        else:
            e = s + timedelta(minutes=int(parsed.get("duration_minutes") or 60))
    except (ValueError, KeyError):
        return _msg(req, "I couldn't read the time — try e.g. “block 3–5pm tomorrow for Pantheon”.", decision)
    p = await cal.propose("create", event={"title": parsed.get("title") or title, "start": s.isoformat(),
                                           "end": e.isoformat()}, source="chat")
    return _proposal_reply(req, decision, p, "(parsed with the local model — double-check the time)")
