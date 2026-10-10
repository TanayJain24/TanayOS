"""Tiny iCalendar (RFC 5545) reader for the Brightspace calendar feed + course-code / deadline-type helpers.

Pure functions, stdlib only (no network). Handles line unfolding, escapes, VEVENT with DTSTART/DTEND in UTC ("Z"),
floating, TZID=… and all-day (VALUE=DATE) form, SUMMARY/DESCRIPTION/LOCATION/URL/UID/CATEGORIES, and a basic RRULE
(FREQ=DAILY|WEEKLY|MONTHLY, INTERVAL, COUNT, UNTIL, BYDAY for weekly) + EXDATE."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

# Windows-style TZIDs some exporters use -> IANA
_TZ_ALIASES = {
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "US Eastern Standard Time": "America/Indiana/Indianapolis",
}

MAX_OCCURRENCES = 200


@dataclass
class IcsEvent:
    uid: str
    summary: str = ""
    description: str = ""
    location: str = ""
    url: str = ""
    categories: str = ""
    start: datetime | None = None  # aware (UTC) — all-day events: 23:59 local on that day
    end: datetime | None = None
    all_day: bool = False
    rrule: str = ""
    recurrence_id: str = ""
    extra: dict = field(default_factory=dict)


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return [ln for ln in lines if ln.strip()]


def _unescape(v: str) -> str:
    out, i = [], 0
    while i < len(v):
        c = v[i]
        if c == "\\" and i + 1 < len(v):
            n = v[i + 1]
            out.append("\n" if n in "nN" else n)
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _split_line(line: str) -> tuple[str, dict[str, str], str]:
    # NAME;PARAM=a;PARAM2="b:c":value  (colons inside quotes belong to params)
    in_q = False
    for i, c in enumerate(line):
        if c == '"':
            in_q = not in_q
        elif c == ":" and not in_q:
            head, value = line[:i], line[i + 1:]
            break
    else:
        return line.upper(), {}, ""
    parts = head.split(";")
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _zone(tzid: str | None, default_tz: tzinfo) -> tzinfo:
    if not tzid:
        return default_tz
    tzid = _TZ_ALIASES.get(tzid, tzid)
    try:
        return ZoneInfo(tzid)
    except Exception:
        # "/mozilla.org/20050126_1/America/New_York" style prefixes
        m = re.search(r"([A-Za-z_]+/[A-Za-z_]+(?:/[A-Za-z_]+)?)$", tzid)
        if m:
            try:
                return ZoneInfo(m.group(1))
            except Exception:
                pass
        return default_tz


def parse_dt(value: str, params: dict[str, str], default_tz: tzinfo) -> tuple[datetime | None, bool]:
    """-> (aware UTC datetime, all_day). All-day dates become 23:59 local time (a deadline "that day")."""
    v = value.strip()
    try:
        if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", v):
            d = datetime.strptime(v[:8], "%Y%m%d").date()
            return datetime.combine(d, time(23, 59), default_tz).astimezone(timezone.utc), True
        if v.endswith("Z"):
            return datetime.strptime(v[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc), False
        naive = datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
        return naive.replace(tzinfo=_zone(params.get("TZID"), default_tz)).astimezone(timezone.utc), False
    except ValueError:
        return None, False


def parse_ics(text: str, default_tz: tzinfo = timezone.utc) -> list[IcsEvent]:
    events: list[IcsEvent] = []
    cur: IcsEvent | None = None
    depth = 0  # nested components inside VEVENT (VALARM) are skipped
    exdates: list[datetime] = []
    for line in _unfold(text):
        name, params, value = _split_line(line)
        if name == "BEGIN":
            if value.upper() == "VEVENT" and cur is None:
                cur, depth, exdates = IcsEvent(uid=""), 0, []
            elif cur is not None:
                depth += 1
            continue
        if name == "END":
            if cur is not None and depth:
                depth -= 1
            elif cur is not None and value.upper() == "VEVENT":
                cur.extra["exdates"] = exdates
                if not cur.uid:
                    cur.uid = f"{cur.summary}|{cur.start.isoformat() if cur.start else ''}"
                if cur.start is not None:
                    events.append(cur)
                cur = None
            continue
        if cur is None or depth:
            continue
        if name == "UID":
            cur.uid = value.strip()
        elif name == "SUMMARY":
            cur.summary = _unescape(value).strip()
        elif name == "DESCRIPTION":
            cur.description = _unescape(value).strip()
        elif name == "LOCATION":
            cur.location = _unescape(value).strip()
        elif name == "URL":
            cur.url = value.strip()
        elif name == "CATEGORIES":
            cur.categories = _unescape(value).strip()
        elif name == "DTSTART":
            cur.start, cur.all_day = parse_dt(value, params, default_tz)
        elif name == "DTEND":
            cur.end, _ = parse_dt(value, params, default_tz)
        elif name == "RRULE":
            cur.rrule = value.strip()
        elif name == "RECURRENCE-ID":
            cur.recurrence_id = value.strip()
        elif name == "EXDATE":
            for part in value.split(","):
                dt, _ = parse_dt(part, params, default_tz)
                if dt:
                    exdates.append(dt)
    return events


_DAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}


def expand(ev: IcsEvent, window_start: datetime, window_end: datetime) -> list[tuple[datetime, datetime | None]]:
    """Occurrences (start, end) of an event inside [window_start, window_end]. No RRULE → the single occurrence."""
    if ev.start is None:
        return []
    dur = (ev.end - ev.start) if ev.end else None
    if not ev.rrule:
        return [(ev.start, ev.end)] if window_start <= ev.start <= window_end else []
    rule = {}
    for part in ev.rrule.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            rule[k.upper()] = v.upper()
    freq = rule.get("FREQ", "")
    try:
        interval = max(1, int(rule.get("INTERVAL", "1")))
    except ValueError:
        interval = 1
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = None
    if rule.get("UNTIL"):
        until, _ = parse_dt(rule["UNTIL"], {}, timezone.utc)
    exdates = set(ev.extra.get("exdates") or [])
    byday = [_DAYS[d[-2:]] for d in rule.get("BYDAY", "").split(",") if d[-2:] in _DAYS]

    out: list[tuple[datetime, datetime | None]] = []
    n = 0

    def emit(s: datetime) -> bool:
        nonlocal n
        if until and s > until:
            return False
        n += 1
        if count is not None and n > count:
            return False
        if s not in exdates and window_start <= s <= window_end:
            out.append((s, s + dur if dur is not None else None))
        return len(out) < MAX_OCCURRENCES and s <= window_end

    start = ev.start
    if freq == "DAILY":
        s = start
        while emit(s):
            s += timedelta(days=interval)
    elif freq == "WEEKLY":
        days = sorted(byday) or [start.weekday()]
        week0 = start - timedelta(days=start.weekday())
        k = 0
        go = True
        while go and k < 1000:
            for d in days:
                s = week0 + timedelta(weeks=k * interval, days=d)
                if s < start:
                    continue
                if not emit(s):
                    go = False
                    break
            k += 1
    elif freq == "MONTHLY":
        k = 0
        while k < 240:
            y, m = divmod(start.month - 1 + k * interval, 12)
            try:
                s = start.replace(year=start.year + y, month=m + 1)
            except ValueError:  # e.g. the 31st in a 30-day month: skipped, like RFC 5545
                k += 1
                continue
            if not emit(s):
                break
            k += 1
    else:  # unsupported rule: just the first occurrence
        return [(ev.start, ev.end)] if window_start <= ev.start <= window_end else []
    return out


# ------------------------------------------------------------------ course codes / types

# words that look like "<SUBJ> <3 digits>" but aren't courses
_NOT_SUBJECTS = {"HW", "ROOM", "RM", "LAB", "PAGE", "PG", "CH", "SEC", "LEC", "REC", "PSO", "UNIT", "WEEK", "WK", "EX",
                 "Q", "QUIZ", "EXAM", "PART", "PROJ", "PROJECT", "TEST", "PM", "AM", "EST", "EDT", "CST", "CDT", "UTC",
                 "GMT", "FALL", "SPRING", "SUMMER", "DAY", "NO", "ID", "PS", "PSET", "MP", "PA", "PE", "MT", "FINAL",
                 "TERM", "ASSIGNMENT", "HOMEWORK", "MIDTERM", "SECTION", "CLASS", "LECTURE", "STEP", "LEVEL", "VERSION",
                 "V", "PHASE", "GROUP", "TEAM", "MODULE", "TOPIC", "CHAPTER", "SLIDE", "SLIDES", "BUILDING", "HALL"}
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]{2,5})[ \-_]?(\d{3})(\d{2})?(?![0-9])")


def normalize_code(text: str) -> str | None:
    """"CS 37300" / "CS37300" / "cs373" / "CS-373" → "CS373". None if it doesn't look like a course code."""
    m = _CODE_RE.fullmatch(text.strip()) or _CODE_RE.search(text.strip())
    if not m:
        return None
    subj = m.group(1).upper()
    if subj in _NOT_SUBJECTS:
        return None
    return f"{subj}{m.group(2)}"


def find_codes(text: str, *, upper_only: bool = True) -> list[str]:
    """All course codes in free text, in order, deduped. With upper_only, the subject must be written in capitals
    ("CS 373", not "cs 373") unless the text has no capitals at all (chat messages are often lower-case)."""
    out: list[str] = []
    if not text:
        return out
    lower_text = text == text.lower()
    for m in _CODE_RE.finditer(text):
        subj = m.group(1)
        if upper_only and not lower_text and subj != subj.upper():
            continue
        subj = subj.upper()
        if subj in _NOT_SUBJECTS:
            continue
        code = f"{subj}{m.group(2)}"
        if code not in out:
            out.append(code)
    return out


def course_for(*texts: str, known: list[str] | None = None) -> str:
    """Best course code across several fields (summary first). Known class codes (from Classes) win."""
    found: list[str] = []
    for t in texts:
        for c in find_codes(t or ""):
            if c not in found:
                found.append(c)
    if known:
        for c in found:
            if c in known:
                return c
    return found[0] if found else ""


_TYPE_RULES = [
    ("exam", re.compile(r"\b(exam|midterm|mid-term|final exam|finals?\b(?! project)|test\b)", re.I)),
    ("quiz", re.compile(r"\bquiz(zes)?\b", re.I)),
    ("discussion", re.compile(r"\b(discussion|forum|discussion post|reply|replies)\b", re.I)),
    ("assignment", re.compile(r"\b(homework|hw\s?\d*|assignment|project|lab|problem set|pset|ps\s?\d+|paper|essay|"
                              r"report|submission|programming|written|worksheet|reading response|due)\b", re.I)),
]


def classify(title: str, *more: str) -> str:
    for kind, rx in _TYPE_RULES:
        if rx.search(title or ""):
            return kind
    for kind, rx in _TYPE_RULES:
        if any(rx.search(t or "") for t in more):
            return kind
    return "other"


# D2L calendar suffixes. "Available"/"Start" events are not deadlines and are skipped.
_SUFFIX_DEADLINE = re.compile(r"\s*[-–:]\s*(due|availability ends|ends|end date|closes|deadline)\s*$", re.I)
_SUFFIX_START = re.compile(r"\s*[-–:]\s*(available|availability starts|starts|start date|opens|begins)\s*$", re.I)


def clean_title(summary: str) -> tuple[str, str]:
    """-> (title without the D2L suffix, kind of event: "deadline" | "start" | "event")."""
    s = (summary or "").strip()
    if _SUFFIX_START.search(s):
        return _SUFFIX_START.sub("", s).strip(), "start"
    if _SUFFIX_DEADLINE.search(s):
        return _SUFFIX_DEADLINE.sub("", s).strip(), "deadline"
    return s, "event"


def normalize_title(title: str, course: str = "") -> str:
    """For dedupe: "Homework 03 - Due" ≈ "HW3" ≈ "hw 3 (written)". Drops the course code and filler words."""
    t = (title or "").lower()
    if course:
        t = re.sub(re.escape(course.lower()[:-3]) + r"[ \-_]?" + course[-3:] + r"(\d{2})?", " ", t)
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"\bhomework\b", "hw", t)
    t = re.sub(r"\bassignment\b", "hw", t)
    t = re.sub(r"\bproblem set\b|\bpset\b", "ps", t)
    t = re.sub(r"\bprogramming\b", "prog", t)
    t = re.sub(r"\b(the|a|an|due|submission|submit|deadline|ends|online|on gradescope|gradescope|brightspace)\b", " ", t)
    t = re.sub(r"\b0+(\d)", r"\1", t)
    return re.sub(r"[^a-z0-9]+", "", t)


__all__ = ["IcsEvent", "parse_ics", "parse_dt", "expand", "normalize_code", "find_codes", "course_for", "classify",
           "clean_title", "normalize_title"]
