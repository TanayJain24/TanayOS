"""Read-only Claude Code usage monitor over ~/.claude/projects/**/*.jsonl.

Anthropic doesn't publish exact plan limits; the limits here are self-calibrated estimates."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tanayos_core import ClaudeUsageSnapshot, ClaudeUsageWindow, Event, EventBus

DEFAULT_LIMIT_5H = 8_000_000
DEFAULT_LIMIT_7D = 120_000_000
LEVELS = ("ok", "warn", "high", "critical")
LEVEL_RANK = {lvl: i for i, lvl in enumerate(LEVELS)}
WINDOWS = {"5h": timedelta(hours=5), "7d": timedelta(days=7)}
MAX_AGE = timedelta(days=7)
ACTIVE_SESSION = timedelta(minutes=10)


ALERT_HIGH = 80.0  # user asked for alerts at 80% and 90% only
ALERT_CRITICAL = 90.0
REARM_BELOW = 75.0  # hysteresis: a window must drop under this before the same alert can fire again


def level_for(percent: float) -> str:
    if percent >= ALERT_CRITICAL:
        return "critical"
    if percent >= ALERT_HIGH:
        return "high"
    return "ok"


@dataclass(slots=True)
class UsageEntry:
    ts: datetime
    cwd: str
    session_id: str
    input: int
    output: int
    cache_creation: int
    cache_read: int

    @property
    def weighted(self) -> int:
        return self.input + self.output + self.cache_creation


@dataclass(slots=True)
class _FileState:
    offset: int = 0
    mtime: float = 0.0
    size: int = 0
    ino: int = 0


def _parse_ts(s: Any) -> datetime | None:
    if not isinstance(s, str):
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _setting(settings: Any, name: str, env: str | None = None, default: Any = None) -> Any:
    if settings is not None:
        v = settings.get(name) if isinstance(settings, dict) else getattr(settings, name, None)
        if v not in (None, ""):
            return v
    if env and os.environ.get(env):
        return os.environ[env]
    return default


def macos_notify(title: str, message: str) -> None:
    """Fire-and-forget macOS notification via osascript (no extra deps)."""
    if sys.platform != "darwin" or os.environ.get("TANAYOS_NOTIFY", "1") == "0":
        return

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    try:
        subprocess.Popen(["osascript", "-e", f'display notification "{esc(message)}" with title "{esc(title)}"'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


class ClaudeUsageScanner:
    """Incremental, deduplicating scan. Thread-safe; call scan() from a worker thread."""

    def __init__(self, projects_dir: Path) -> None:
        self.projects_dir = Path(projects_dir)
        self._files: dict[str, _FileState] = {}
        self._entries: dict[tuple[str, str], UsageEntry] = {}
        self._lock = threading.Lock()

    def scan(self, now: datetime | None = None) -> list[UsageEntry]:
        now = now or datetime.now(timezone.utc)
        cutoff = now - MAX_AGE
        cutoff_ts = cutoff.timestamp()
        with self._lock:
            if self.projects_dir.is_dir():
                for path in self.projects_dir.rglob("*.jsonl"):
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    if st.st_mtime < cutoff_ts:
                        continue
                    key = str(path)
                    fs = self._files.get(key)
                    if fs is None or st.st_ino != fs.ino or st.st_size < fs.offset:
                        fs = self._files[key] = _FileState(ino=st.st_ino)
                    if st.st_size == fs.size and st.st_mtime == fs.mtime:
                        continue
                    self._read_from(path, fs)
                    fs.size, fs.mtime = st.st_size, st.st_mtime
            # prune
            self._entries = {k: e for k, e in self._entries.items() if e.ts >= cutoff}
            return list(self._entries.values())

    def _read_from(self, path: Path, fs: _FileState) -> None:
        try:
            with open(path, "rb") as f:
                f.seek(fs.offset)
                data = f.read()
        except OSError:
            return
        end = data.rfind(b"\n")
        if end < 0:
            return  # no complete line yet
        for raw in data[: end + 1].splitlines():
            self._ingest(raw)
        fs.offset += end + 1

    def _ingest(self, raw: bytes) -> None:
        if b'"usage"' not in raw:  # cheap filter before json parsing
            return
        try:
            d = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(d, dict) or d.get("type") != "assistant":
            return
        msg = d.get("message") or {}
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict):
            return
        ts = _parse_ts(d.get("timestamp"))
        if ts is None:
            return
        mid = msg.get("id") or d.get("uuid") or ""
        rid = d.get("requestId") or ""
        if not mid and not rid:
            return

        def n(k: str) -> int:
            v = usage.get(k)
            return int(v) if isinstance(v, (int, float)) else 0

        entry = UsageEntry(ts=ts, cwd=d.get("cwd") or "", session_id=d.get("sessionId") or "",
                           input=n("input_tokens"), output=n("output_tokens"),
                           cache_creation=n("cache_creation_input_tokens"),
                           cache_read=n("cache_read_input_tokens"))
        key = (mid, rid)
        prev = self._entries.get(key)
        # streamed content blocks repeat the same message; keep the most complete usage
        if prev is None or entry.weighted + entry.cache_read >= prev.weighted + prev.cache_read:
            self._entries[key] = entry


def peak_window(entries: list[UsageEntry], span: timedelta) -> tuple[int, datetime | None]:
    """Largest weighted-token total over any rolling window of length `span` (two-pointer)."""
    es = sorted(entries, key=lambda e: e.ts)
    best, best_start, total, j = 0, None, 0, 0
    for i, e in enumerate(es):
        total += e.weighted
        while es[j].ts <= e.ts - span:
            total -= es[j].weighted
            j += 1
        if total > best:
            best, best_start = total, es[j].ts
    return best, best_start


class ClaudeUsageMonitorImpl:
    def __init__(self, settings: Any = None, *, notifier: Callable[[str, str], None] | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        pdir = _setting(settings, "claude_projects_dir", "CLAUDE_PROJECTS_DIR",
                        str(Path.home() / ".claude" / "projects"))
        self.scanner = ClaudeUsageScanner(Path(pdir).expanduser())
        self.limits = {
            "5h": int(_setting(settings, "claude_limit_5h_tokens", "CLAUDE_LIMIT_5H_TOKENS", DEFAULT_LIMIT_5H)),
            "7d": int(_setting(settings, "claude_limit_7d_tokens", "CLAUDE_LIMIT_7D_TOKENS", DEFAULT_LIMIT_7D)),
        }
        # optional: map cwd -> project id (list of ProjectConfig-like objects with .id/.path)
        self.project_paths: list[tuple[str, str]] = []
        for p in _setting(settings, "projects", None, []) or []:
            pid = p.get("id") if isinstance(p, dict) else getattr(p, "id", None)
            ppath = p.get("path") if isinstance(p, dict) else getattr(p, "path", None)
            if pid and ppath:
                self.project_paths.append((pid, str(Path(ppath).expanduser())))
        self.notifier = notifier or macos_notify
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        # Which alert level each window has already sent; persisted so restarts don't re-alert.
        sp = _setting(settings, "alert_state_path", "TANAYOS_USAGE_ALERT_STATE", "")
        self.alert_state_path = Path(sp).expanduser() if sp else None
        self._notified: dict[str, str] = {"5h": "ok", "7d": "ok"}
        if self.alert_state_path and self.alert_state_path.is_file():
            try:
                self._notified.update(json.loads(self.alert_state_path.read_text()))
            except (ValueError, OSError):
                pass

    def _project_key(self, cwd: str) -> str:
        for pid, ppath in self.project_paths:
            root = Path(ppath)
            wt_parents = (str(root.parent / f"{root.name}-wt"), str(root.parent / f"{root.name}-tanayos-wt"))
            if cwd == ppath or cwd.startswith(ppath + os.sep) or any(cwd.startswith(w + os.sep) for w in wt_parents):
                return pid
        return cwd or "unknown"

    def compute(self, entries: list[UsageEntry], now: datetime) -> ClaudeUsageSnapshot:
        windows = []
        by_project: dict[str, int] = {}
        for name, span in WINDOWS.items():
            start = now - span
            es = [e for e in entries if start < e.ts <= now + timedelta(minutes=5)]
            inp = sum(e.input for e in es)
            out = sum(e.output for e in es)
            cc = sum(e.cache_creation for e in es)
            cr = sum(e.cache_read for e in es)
            weighted = inp + out + cc
            limit = max(1, self.limits[name])
            pct = round(100.0 * weighted / limit, 2)
            resets = (min(e.ts for e in es) + span) if es else None
            windows.append(ClaudeUsageWindow(
                window=name, input_tokens=inp, output_tokens=out, cache_read_tokens=cr,
                cache_creation_tokens=cc, messages=len(es), weighted_tokens=weighted,
                limit=self.limits[name], percent=pct, level=level_for(pct), resets_at=resets))
            if name == "5h":
                for e in es:
                    k = self._project_key(e.cwd)
                    by_project[k] = by_project.get(k, 0) + e.weighted
        active = {e.session_id for e in entries if e.ts >= now - ACTIVE_SESSION and e.session_id}
        return ClaudeUsageSnapshot(computed_at=now, windows=windows,
                                   by_project=dict(sorted(by_project.items(), key=lambda kv: -kv[1])),
                                   active_sessions=len(active))

    async def snapshot(self) -> ClaudeUsageSnapshot:
        now = self.clock()
        entries = await asyncio.to_thread(self.scanner.scan, now)
        return self.compute(entries, now)

    async def calibration(self) -> dict:
        """Peak rolling usage over the last 7 days — basis for choosing CLAUDE_LIMIT_* values."""
        now = self.clock()
        entries = await asyncio.to_thread(self.scanner.scan, now)
        p5, p5_start = peak_window(entries, WINDOWS["5h"])
        total7 = sum(e.weighted for e in entries)
        return {"peak_5h_weighted": p5, "peak_5h_start": p5_start.isoformat() if p5_start else None,
                "total_7d_weighted": total7, "messages_7d": len(entries)}

    def check_warnings(self, snap: ClaudeUsageSnapshot) -> list[dict]:
        """Return warnings for upward level crossings; each level fires once per window until the
        level drops again."""
        out = []
        before = dict(self._notified)
        for w in snap.windows:
            prev = self._notified.get(w.window, "ok")
            if w.percent < REARM_BELOW:
                self._notified[w.window] = "ok"  # re-arm only after a real drop
                continue
            if LEVEL_RANK[w.level] > LEVEL_RANK[prev]:
                out.append({"level": w.level, "window": w.window, "percent": w.percent,
                            "message": (f"Claude Code usage {w.percent:.0f}% of your {w.window} estimate "
                                        f"({w.weighted_tokens:,}/{w.limit:,} weighted tokens)"
                                        + (f"; window resets ~{w.resets_at:%H:%M} UTC" if w.resets_at and w.window == "5h" else "")
                                        + ". Limits are self-calibrated estimates.")})
                self._notified[w.window] = w.level  # rises record; small dips don't re-arm
        if self._notified != before and self.alert_state_path:
            try:
                self.alert_state_path.parent.mkdir(parents=True, exist_ok=True)
                self.alert_state_path.write_text(json.dumps(self._notified))
            except OSError:
                pass
        return out

    async def tick(self, bus: EventBus) -> ClaudeUsageSnapshot:
        snap = await self.snapshot()
        await bus.publish(Event(type="usage.claude", data=snap.model_dump(mode="json")))
        for warn in self.check_warnings(snap):
            await bus.publish(Event(type="usage.warning", data=warn))
            try:
                self.notifier(f"TanayOS · Claude usage {warn['level']}", warn["message"])
            except Exception:
                pass
        return snap

    async def run(self, bus: EventBus, interval_s: float = 60.0) -> None:
        while True:
            try:
                await self.tick(bus)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # never let the monitor die
                print(f"[usage-monitor] scan failed: {exc!r}")
            await asyncio.sleep(interval_s)
