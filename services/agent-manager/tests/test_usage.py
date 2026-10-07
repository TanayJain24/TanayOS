import asyncio
import json
import os
import time
from datetime import datetime, timedelta, timezone

from tanayos_agents import build_claude_usage_monitor, level_for, peak_window
from tanayos_agents.usage import ClaudeUsageMonitorImpl
from tanayos_core import EventBus, ProjectConfig

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)


def entry(mid, ts, inp=0, out=0, cc=0, cr=0, cwd="/w/a", sess="s1", rid=None):
    return json.dumps({
        "type": "assistant", "timestamp": ts.isoformat().replace("+00:00", "Z"), "cwd": cwd,
        "sessionId": sess, "requestId": rid or f"req-{mid}", "uuid": f"u-{mid}-{os.urandom(2).hex()}",
        "message": {"id": mid, "role": "assistant", "usage": {
            "input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": cc,
            "cache_read_input_tokens": cr}}})


def write(path, lines, mode="w"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, mode) as f:
        for l in lines:
            f.write(l + "\n")


def monitor(tmp_path, l5=1000, l7=10000, projects=None, notes=None):
    settings = {"claude_projects_dir": str(tmp_path / "projects"), "claude_limit_5h_tokens": l5,
                "claude_limit_7d_tokens": l7, "projects": projects or []}
    m = ClaudeUsageMonitorImpl(settings, notifier=lambda t, msg: (notes if notes is not None else []).append(msg),
                               clock=lambda: NOW)
    return m


def test_levels():
    # alerts only at 80% and 90%
    assert [level_for(p) for p in (0, 60, 79.9, 80, 89.9, 90, 200)] == ["ok", "ok", "ok", "high", "high", "critical", "critical"]


def test_windows_dedupe_and_by_project(tmp_path):
    p = tmp_path / "projects" / "-w-a" / "s1.jsonl"
    write(p, [
        entry("m1", NOW - timedelta(hours=1), inp=10, out=90, cc=100, cr=5000),
        entry("m1", NOW - timedelta(hours=1), inp=10, out=90, cc=100, cr=5000),  # duplicate block
        entry("m2", NOW - timedelta(hours=6), inp=1, out=1, cc=0, cwd="/w/b", sess="s2"),
        entry("m3", NOW - timedelta(days=8), inp=999, out=999),  # too old
        '{"type":"user","message":{"content":"hi"}}',
        "not json",
    ])
    # subagent file in a nested dir with a different message
    write(tmp_path / "projects" / "-w-a" / "s1" / "subagents" / "agent-x.jsonl",
          [entry("m4", NOW - timedelta(minutes=5), out=50, cwd="/w/a-wt/abc", sess="s1")])
    proj = [ProjectConfig(id="alpha", name="A", path="/w/a")]
    m = monitor(tmp_path, l5=500, l7=1000, projects=proj)
    snap = asyncio.run(m.snapshot())
    w5, w7 = snap.windows
    assert w5.window == "5h" and w5.messages == 2
    assert w5.weighted_tokens == 10 + 90 + 100 + 50 and w5.cache_read_tokens == 5000
    assert w5.percent == 50.0 and w5.level == "ok"
    assert w5.resets_at == NOW - timedelta(hours=1) + timedelta(hours=5)
    assert w7.messages == 3 and w7.weighted_tokens == 252
    assert snap.by_project == {"alpha": 250}  # worktree cwd maps to the project
    assert snap.active_sessions == 1


def test_incremental_scan(tmp_path):
    p = tmp_path / "projects" / "x" / "s.jsonl"
    write(p, [entry("m1", NOW - timedelta(minutes=30), out=100)])
    m = monitor(tmp_path)
    assert asyncio.run(m.snapshot()).windows[0].weighted_tokens == 100
    off = next(iter(m.scanner._files.values())).offset
    assert off == p.stat().st_size
    # partial line: not consumed until it is complete
    with open(p, "a") as f:
        f.write(entry("m2", NOW - timedelta(minutes=20), out=7)[:30])
    os.utime(p, (time.time() + 1, time.time() + 1))
    assert asyncio.run(m.snapshot()).windows[0].weighted_tokens == 100
    write(p, [entry("m1", NOW - timedelta(minutes=30), out=100)], mode="w")  # truncated/rewritten
    write(p, [entry("m2", NOW - timedelta(minutes=20), out=7)], mode="a")
    os.utime(p, (time.time() + 2, time.time() + 2))
    assert asyncio.run(m.snapshot()).windows[0].weighted_tokens == 107


def test_old_files_skipped(tmp_path):
    p = tmp_path / "projects" / "x" / "old.jsonl"
    write(p, [entry("m1", NOW - timedelta(minutes=30), out=100)])
    old = time.time() - 8 * 86400
    os.utime(p, (old, old))
    m = monitor(tmp_path)
    m.clock = lambda: datetime.now(timezone.utc)
    assert asyncio.run(m.snapshot()).windows[0].messages == 0


def test_warnings_fire_once_per_level(tmp_path):
    p = tmp_path / "projects" / "x" / "s.jsonl"
    notes = []
    m = monitor(tmp_path, l5=1000, l7=100000, notes=notes)
    m.alert_state_path = tmp_path / "alerts.json"
    bus = EventBus()
    events = []

    async def h(e):
        events.append(e)

    bus.subscribe(h)

    async def tick():
        await m.tick(bus)
        await asyncio.sleep(0.01)

    def add(mid, tokens, ago=timedelta(minutes=10)):
        write(p, [entry(mid, NOW - ago, out=tokens)], mode="a")
        os.utime(p, (time.time() + len(events), time.time() + len(events)))

    async def main():
        add("a", 100)
        await tick()  # 10% ok
        add("b", 550)
        await tick()  # 65% -> no alert below 80%
        add("c", 200)
        await tick()  # 85% high
        await tick()  # still high -> no new alert
        add("d", 150)
        await tick()  # 100% critical
        await tick()

    asyncio.run(main())
    warns = [e.data for e in events if e.type == "usage.warning"]
    assert [(w["level"], w["window"]) for w in warns] == [("high", "5h"), ("critical", "5h")]
    assert warns[0]["percent"] == 85.0 and "estimate" in warns[0]["message"]
    assert len(notes) == 2

    # a restarted monitor with the same state file doesn't alert again
    m2 = monitor(tmp_path, l5=1000, l7=100000, notes=notes)
    m2.alert_state_path = m.alert_state_path
    m2._notified.update(__import__("json").loads(m.alert_state_path.read_text()))
    m2.clock = m.clock
    assert m2.check_warnings(asyncio.run(m2.snapshot())) == []
    assert sum(e.type == "usage.claude" for e in events) == 6

    # usage ages out -> level drops -> rising again warns again
    m.clock = lambda: NOW + timedelta(hours=6)
    asyncio.run(m.tick(bus))
    assert m._notified["5h"] == "ok"
    snap = m.compute([], NOW)
    assert m.check_warnings(snap) == []


def test_peak_window():
    from tanayos_agents.usage import UsageEntry
    es = [UsageEntry(NOW + timedelta(hours=h), "", "", 0, t, 0, 0) for h, t in [(0, 10), (1, 20), (4, 30), (6, 40), (12, 1)]]
    best, start = peak_window(es, timedelta(hours=5))
    assert best == 70 and start == NOW + timedelta(hours=4)


def test_build_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_LIMIT_5H_TOKENS", "123")
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path))
    m = build_claude_usage_monitor()
    assert m.limits["5h"] == 123 and m.limits["7d"] == 120_000_000
    snap = asyncio.run(m.snapshot())
    assert snap.windows[0].weighted_tokens == 0
