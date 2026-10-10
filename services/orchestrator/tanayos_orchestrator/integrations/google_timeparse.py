"""Small, deterministic date/time phrase parser for calendar chat ("tomorrow", "this week", "fri at 3",
"3-5pm", "2 hours", "move my 3pm to 5"). Everything is relative to the machine's local timezone; tests
monkeypatch `now()`."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
    "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "half a": 0.5, "half an": 0.5}


def now() -> datetime:
    return datetime.now().astimezone()


def local_tz() -> tzinfo:
    return now().tzinfo  # type: ignore[return-value]


def at(d: date, h: int = 0, m: int = 0) -> datetime:
    """Local datetime for a date + wall-clock time (handles DST via astimezone on a naive value)."""
    tz = local_tz()
    naive = datetime.combine(d, time(h % 24, m)) + (timedelta(days=1) if h >= 24 else timedelta())
    try:
        return naive.astimezone(tz) if tz is not None else naive.astimezone()
    except (OverflowError, ValueError):
        return naive.replace(tzinfo=tz)


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt.astimezone(local_tz())


def parse_iso(value: str) -> datetime:
    """ISO date or datetime -> aware local datetime (a bare date is local midnight)."""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return at(date.fromisoformat(value))
    return to_local(datetime.fromisoformat(value.replace("Z", "+00:00")))


# ------------------------------------------------------------------ days

@dataclass
class DayRange:
    start: date
    end: date  # exclusive
    label: str

    @property
    def days(self) -> int:
        return (self.end - self.start).days


_DAY_WORDS = r"(?:today|tonight|tomorrow|tmrw|tmr|this week|next week|my week|the week|weekend|week)"


def _next_weekday(today: date, wd: int, *, allow_today: bool = True) -> date:
    delta = (wd - today.weekday()) % 7
    if delta == 0 and not allow_today:
        delta = 7
    return today + timedelta(days=delta)


def parse_date(text: str, ref: datetime | None = None) -> date | None:
    """A single explicit or relative day in `text` ("tomorrow", "friday", "oct 12", "10/12"), else None."""
    r = parse_day_range(text, ref)
    return r.start if r and r.days == 1 else None


def parse_day_range(text: str, ref: datetime | None = None) -> DayRange | None:
    ref = ref or now()
    today = ref.date()
    t = text.lower()
    if re.search(r"\bday after tomorrow\b", t):
        d = today + timedelta(days=2)
        return DayRange(d, d + timedelta(days=1), fmt_day(d))
    if re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", t):
        return DayRange(today, today + timedelta(days=1), "today")
    if re.search(r"\b(tomorrow|tmrw|tmr|tomorow)\b", t):
        d = today + timedelta(days=1)
        return DayRange(d, d + timedelta(days=1), "tomorrow")
    if re.search(r"\bnext week\b", t):
        start = _next_weekday(today, 0, allow_today=False)
        return DayRange(start, start + timedelta(days=7), "next week")
    if re.search(r"\b(this |the )?weekend\b", t):
        sat = today if today.weekday() == 5 else (today - timedelta(days=1) if today.weekday() == 6
                                                  else _next_weekday(today, 5))
        start = max(sat, today)
        return DayRange(start, sat + timedelta(days=2), "this weekend")
    m = re.search(r"\bin (\d+|a|one|two|three|four|five|six) days?\b", t)
    if m:
        n = int(NUMBER_WORDS.get(m.group(1), m.group(1)) if not m.group(1).isdigit() else m.group(1))
        d = today + timedelta(days=n)
        return DayRange(d, d + timedelta(days=1), fmt_day(d))
    d = _explicit_date(t, today)
    if d is not None:
        return DayRange(d, d + timedelta(days=1), fmt_day(d))
    m = re.search(r"\b(next |this |on |coming )?(" + "|".join(sorted(WEEKDAYS, key=len, reverse=True)) + r")\b", t)
    if m and (m.group(1) or len(m.group(2)) > 3 or m.group(2) in ("fri", "thu", "tue")):
        d = _next_weekday(today, WEEKDAYS[m.group(2)], allow_today=(m.group(1) or "").strip() != "next")
        return DayRange(d, d + timedelta(days=1), fmt_day(d))
    if re.search(r"\b(this|my|the|whole|rest of (the|my)) week\b|\bweek\b", t):
        return DayRange(today, today + timedelta(days=7), "this week")
    return None


def _explicit_date(t: str, today: date) -> date | None:
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    months = "|".join(sorted(MONTHS, key=len, reverse=True))
    m = re.search(rf"\b({months})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", t) or None
    mon = day = None
    if m:
        mon, day = MONTHS[m.group(1)], int(m.group(2))
    else:
        m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({months})\b", t)
        if m:
            mon, day = MONTHS[m.group(2)], int(m.group(1))
        else:
            m = re.search(r"(?<![\d:])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\d:])", t)
            if m:
                mon, day = int(m.group(1)), int(m.group(2))
                if m.group(3):
                    y = int(m.group(3))
                    y = y + 2000 if y < 100 else y
                    try:
                        return date(y, mon, day)
                    except ValueError:
                        return None
    if mon is None or day is None:
        return None
    try:
        d = date(today.year, mon, day)
    except ValueError:
        return None
    if d < today - timedelta(days=1):
        try:
            d = date(today.year + 1, mon, day)
        except ValueError:
            return None
    return d


# ------------------------------------------------------------------ times

@dataclass
class ClockTime:
    hour: int  # 0-23 after inference
    minute: int
    explicit: bool  # am/pm (or 24h / noon) given

    def on(self, d: date) -> datetime:
        return at(d, self.hour, self.minute)


_AMPM = r"(a\.m\.|p\.m\.|am|pm)"
# 3, 3pm, 3 pm, 3:30, 3:30pm, 3p (glued single letter)
TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?(?:\s*(a\.m\.|p\.m\.|am|pm)|(a|p))?(?![\w/])", re.I)


def _mk(h: int, m: int, ampm: str | None) -> ClockTime | None:
    if m > 59:
        return None
    if ampm:
        ap = ampm.lower().replace(".", "")[0]
        if not 1 <= h <= 12:
            return None
        h = (h % 12) + (12 if ap == "p" else 0)
        return ClockTime(h, m, True)
    if h > 23:
        return None
    if h >= 13 or h == 0:
        return ClockTime(h, m, True)
    return ClockTime(h, m, False)


def default_meridiem(t: ClockTime) -> ClockTime:
    """Bare "3" means 3 PM; "9" means 9 AM; "12" noon."""
    if t.explicit:
        return t
    h = t.hour
    if 1 <= h <= 7:
        h += 12
    return ClockTime(h, t.minute, False)


def near(t: ClockTime, ref_hour: int) -> ClockTime:
    """A bare hour interpreted closest to `ref_hour` (prefer later on ties): "move my 3pm to 5" -> 17."""
    if t.explicit:
        return t
    cands = [t.hour % 12, t.hour % 12 + 12]
    best = min(cands, key=lambda c: (abs(c - ref_hour), -c))
    return ClockTime(best, t.minute, False)


def parse_time_token(s: str) -> ClockTime | None:
    s = s.strip().lower()
    if s in ("noon", "midday"):
        return ClockTime(12, 0, True)
    if s == "midnight":
        return ClockTime(0, 0, True)
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(a\.m\.|p\.m\.|am|pm|a|p)?", s)
    if not m:
        return None
    return _mk(int(m.group(1)), int(m.group(2) or 0), m.group(3))


def find_times(text: str) -> list[tuple[ClockTime, int, int]]:
    """Clock times in text as (time, start, end) spans. Bare numbers only count after at/to/from/until/by/@/-
    or "my", or when they carry minutes; never when followed by a duration/date unit."""
    out: list[tuple[ClockTime, int, int]] = []
    t = text.lower()
    for m in re.finditer(r"\b(noon|midday|midnight)\b", t):
        out.append((parse_time_token(m.group(1)), m.start(), m.end()))  # type: ignore[arg-type]
    for m in TIME_RE.finditer(t):
        h, mi, ap = int(m.group(1)), m.group(2), m.group(3) or m.group(4)
        tail = t[m.end():m.end() + 12]
        if re.match(r"\s*(hours?|hrs?|h\b|minutes?|mins?|m\b|days?|weeks?|people|x\b|/|st\b|nd\b|rd\b|th\b|-\s*\d+\s*(hours?|hrs?|min))", tail):
            continue
        head = t[max(0, m.start() - 10):m.start()]
        if re.search(r"\b(" + "|".join(MONTHS) + r")\.?\s*$", head):
            continue
        if not ap and not mi and not re.search(
                r"(\bat|\bto|\bfrom|\buntil|\btill|\bby|\bmy|\bthe|\band|\bbetween|\bafter|\bbefore|@|-|–)\s*$", head):
            continue
        ct = _mk(h, int(mi or 0), ap)
        if ct is not None:
            out.append((ct, m.start(), m.end()))
    out.sort(key=lambda x: x[1])
    return out


def parse_time_range(text: str) -> tuple[ClockTime, ClockTime] | None:
    """"3-5pm", "3pm to 5pm", "from 3 to 4:30", "between 2 and 4" -> (start, end) with am/pm inferred."""
    t = text.lower()
    tok = r"(?:\d{1,2}(?::\d{2})?(?:\s*(?:a\.m\.|p\.m\.|am|pm)|[ap])?|noon|midnight)"
    m = re.search(rf"(?<![\d/])\b({tok})\s*(?:-|–|—|\bto\b|\buntil\b|\btill\b|\band\b)\s*({tok})(?![\w/:])", t)
    if not m:
        return None
    if not (re.search(r"\d\s*(am|pm|a\.m\.|p\.m\.|[ap])\b|noon|midnight|:\d|\d\s*[-–—]\s*\d", m.group(0))
            or re.search(r"\b(from|between|at)\s*$", t[max(0, m.start() - 9):m.start()])):
        return None  # "2 to 3 hours", "1 and 2" — not clearly clock times
    a, b = parse_time_token(m.group(1)), parse_time_token(m.group(2))
    if a is None or b is None:
        return None
    # "between 2 and 4 hours" is a duration, not a range
    if re.match(r"\s*(hours?|hrs?|minutes?|mins?)", t[m.end():]):
        return None
    if not b.explicit:
        b = default_meridiem(b)
    if not a.explicit:
        # share b's meridiem when that keeps a before b ("3-5pm"), else default
        cand = ClockTime(a.hour % 12 + (12 if b.hour >= 12 else 0), a.minute, False)
        a = cand if (cand.hour, cand.minute) < (b.hour, b.minute) else default_meridiem(a)
    if (b.hour, b.minute) <= (a.hour, a.minute) and b.hour < 12 and not b.explicit:
        b = ClockTime(b.hour + 12, b.minute, False)
    return a, b


def parse_duration(text: str) -> int | None:
    """Minutes from "2 hours", "90 min", "an hour and a half", "1.5h", "1h30", "half an hour"."""
    t = text.lower()
    m = re.search(r"\b(\d+)\s*h(?:ours?|rs?)?\s*(?:and\s*)?(\d+)\s*m(?:in(?:ute)?s?)?\b", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    m = re.search(r"\b(\d+)h(\d{2})\b", t)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    words = "|".join(sorted((re.escape(k) for k in NUMBER_WORDS), key=len, reverse=True))
    m = re.search(r"\b(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b(\s+and\s+a\s+half)?", t) \
        or re.search(rf"\b({words})\s+(hours?|hrs?|minutes?|mins?)\b(\s+and\s+a\s+half)?", t)
    if m and m.group(2) == "m" and re.match(r"\s*$", t[m.end():m.end() + 1]) and re.search(r"\d\s*a$", t[:m.start(2)]):
        m = None
    if not m:
        if re.search(r"\bhalf (an )?hour\b", t):
            return 30
        return None
    raw = m.group(1)
    n = float(NUMBER_WORDS[raw]) if raw in NUMBER_WORDS else float(raw)
    unit = m.group(2)
    mins = n * 60 if unit.startswith("h") else n
    if m.group(3):
        mins += 30 if unit.startswith("h") else 0
    return int(round(mins)) if mins > 0 else None


# ------------------------------------------------------------------ formatting

def fmt_day(d: date, ref: date | None = None) -> str:
    ref = ref or now().date()
    if d == ref:
        return "Today"
    if d == ref + timedelta(days=1):
        return "Tomorrow"
    return f"{d.strftime('%a %b')} {d.day}"


def fmt_time(dt: datetime) -> str:
    dt = to_local(dt)
    h = dt.hour % 12 or 12
    ap = "AM" if dt.hour < 12 else "PM"
    return f"{h}:{dt.minute:02d} {ap}" if dt.minute else f"{h} {ap}"


def fmt_range(s: datetime, e: datetime) -> str:
    s, e = to_local(s), to_local(e)
    a, b = fmt_time(s), fmt_time(e)
    if s.date() != e.date() and not (e - s <= timedelta(hours=24) and e.hour == 0 and e.minute == 0):
        return f"{fmt_day(s.date())} {a} – {fmt_day(e.date())} {b}"
    if a[-2:] == b[-2:] and s.hour // 12 == e.hour // 12:
        a = a[:-3]
    return f"{a}–{b}"


def fmt_minutes(mins: int) -> str:
    h, m = divmod(int(mins), 60)
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h} hour" + ("s" if h != 1 else "")
    return f"{m} min"
