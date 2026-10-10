"""macOS notifications on new project attention: transitions only, coalesced, deduped on disk across restarts,
settings + endpoints. The sender is always mocked (conftest also hard-disables real delivery)."""
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from tanayos_core import notify as core_notify
from tanayos_core.models import ProjectAttention, ProjectConfig, ReportItem, ShipReport, ShipState, now
from tanayos_orchestrator.notifications import (
    NotificationSettingsStore,
    ProjectNotifier,
    notification_key,
    notification_message,
)
from test_ship import make_client, ship_env, wait_for  # noqa: F401  (ship_env is a fixture)

CFG = ProjectConfig(id="racing", name="Racing AI", path="/x")


def A(kind, message="m", **kw):
    return ProjectAttention(kind=kind, message=message, **kw)


class FakeOrch:
    def __init__(self, data_dir, status="ACTIVE"):
        self.settings = SimpleNamespace(data_dir=data_dir, get=lambda k, d=None: d)
        self.status = status
        self.db = SimpleNamespace(project_row=lambda pid: {"status": self.status})
        self.items: list[ProjectAttention] = []
        self.attention = SimpleNamespace(compute_all=lambda cfgs: {c.id: self.items for c in cfgs})

    def project_configs(self):
        return [CFG]


def make(tmp_path, st=None, status="ACTIVE", fresh_file=True):
    orch = FakeOrch(tmp_path, status)
    if fresh_file:  # pretend a previous start already created notified.json (not the very first start)
        (tmp_path / "notified.json").write_text("{}")
    sent = []
    n = ProjectNotifier(orch, sender=lambda title, msg, **kw: sent.append((title, msg, kw)))
    n._ship_state = lambda cfg: st
    return n, sent, orch


def done_state(**kw):
    rep = ShipReport(fixed=[ReportItem(title=f"f{i}") for i in range(3)], not_fixed=[ReportItem(title="nf")])
    return ShipState(project_id="racing", stage="ready_to_push", agent_id="ag1", report=rep, commits_ahead=2,
                     can_push=True, **kw)


# ------------------------------------------------------------------ units
def test_messages_and_keys():
    st = done_state()
    assert notification_message(A("ready_to_push"), st) == \
        "Claude finished — 3 fixed, 1 not fixed. Needs your approval to push."
    assert notification_message(A("task_done"), st.model_copy(update={"can_push": False, "stage": "idle"})) == \
        "Claude finished — 3 fixed, 1 not fixed. Ready for your review."
    assert notification_message(A("task_done"), None) == "Claude finished. Ready for your review."
    assert notification_message(A("needs_answer", "Which table?"), st) == "Claude has a question for you: Which table?"
    assert notification_message(A("checks_failed"), st) == "Checks failed — review before pushing."
    assert notification_message(A("agent_failed"), st) == "The Claude run failed."
    assert notification_message(A("needs_confirmation"), None) == "Waiting for you to confirm a start."
    # ready_to_push and task_done of one run share a key; a new run gets a new key
    assert notification_key("racing", A("ready_to_push"), st) == notification_key("racing", A("task_done"), st)
    assert notification_key("racing", A("ready_to_push"), st) != \
        notification_key("racing", A("ready_to_push"), st.model_copy(update={"agent_id": "ag2"}))


def test_transition_coalesce_and_restart(tmp_path):
    st = done_state(questions=["Which table?"])
    n, sent, orch = make(tmp_path, st)
    items = [A("needs_answer", "Which table?"), A("ready_to_push"), A("task_done")]
    assert n.observe(CFG, items) == "Claude has a question for you: Which table?"
    assert len(sent) == 1
    title, _, kw = sent[0]
    assert title == "TanayOS · Racing AI"
    assert kw == {"open_url": "http://127.0.0.1:4100/projects/racing", "group": "tanayos-racing"}
    # refresh with the same attention: nothing new
    assert n.observe(CFG, items) is None and len(sent) == 1
    # restart: a new notifier reads notified.json and stays quiet
    n2 = ProjectNotifier(orch, sender=lambda *a, **k: sent.append(a))
    n2._ship_state = lambda cfg: st
    assert n2.observe(CFG, items) is None and len(sent) == 1
    keys = json.loads((tmp_path / "notified.json").read_text())
    assert any("|finished|ag1" in k for k in keys) and any("|needs_answer|ag1|" in k for k in keys)
    # a new run is a new transition
    st2 = done_state().model_copy(update={"agent_id": "ag2"})
    n2._ship_state = lambda cfg: st2
    assert n2.observe(CFG, [A("ready_to_push"), A("task_done")]) == \
        "Claude finished — 3 fixed, 1 not fixed. Needs your approval to push."


def test_finished_kinds_appearing_separately_notify_once(tmp_path):
    n, sent, _ = make(tmp_path, done_state())
    n.observe(CFG, [A("ready_to_push")])
    n.observe(CFG, [A("ready_to_push"), A("task_done")])
    assert len(sent) == 1


def test_busy_run_defers_until_settled(tmp_path):
    st = done_state().model_copy(update={"stage": "checking", "questions": ["Q?"]})
    n, sent, _ = make(tmp_path, st)
    assert n.observe(CFG, [A("needs_answer", "Q?")]) is None and sent == []
    st.stage = "ready_to_push"
    n.observe(CFG, [A("needs_answer", "Q?"), A("ready_to_push"), A("task_done")])
    assert len(sent) == 1 and sent[0][1].startswith("Claude has a question")


def test_needs_work_archived_and_settings(tmp_path):
    n, sent, orch = make(tmp_path, done_state())
    assert n.observe(CFG, [A("needs_work")]) is None and sent == []  # user-generated: never
    # archived: recorded silently
    orch.status = "ARCHIVED"
    assert n.observe(CFG, [A("checks_failed")]) is None and sent == []
    orch.status = "ACTIVE"
    assert n.observe(CFG, [A("checks_failed")]) is None  # already recorded
    # kind disabled -> next most important enabled kind; globally disabled -> nothing
    n.settings.update(kinds={"agent_failed": False})
    st = done_state().model_copy(update={"agent_id": "ag9"})
    n._ship_state = lambda cfg: st
    assert n.observe(CFG, [A("agent_failed"), A("task_done")]).startswith("Claude finished")
    n.settings.update(enabled=False)
    n._ship_state = lambda cfg: st.model_copy(update={"agent_id": "ag10"})
    assert n.observe(CFG, [A("ready_to_push")]) is None
    assert len(sent) == 1


def test_needs_confirmation_keyed_by_message(tmp_path):
    n, sent, _ = make(tmp_path, None)
    t = now()
    a = A("needs_confirmation", "Start?", command="/start racing fix", created_at=t)
    assert n.observe(CFG, [a]) == "Waiting for you to confirm a start."
    assert n.observe(CFG, [a]) is None
    b = A("needs_confirmation", "Start?", command="/start racing fix", created_at=t + timedelta(seconds=5))
    assert n.observe(CFG, [b]) is not None and len(sent) == 2


def test_first_start_is_silent_then_live(tmp_path):
    n, sent, orch = make(tmp_path, done_state(), fresh_file=False)
    orch.items = [A("ready_to_push"), A("task_done")]
    n.startup_check()
    assert sent == [] and (tmp_path / "notified.json").exists()
    # a later start with a pending, never-notified item does notify (it appeared while we were down)
    st = done_state().model_copy(update={"agent_id": "ag2"})
    n2 = ProjectNotifier(orch, sender=lambda t, m, **k: sent.append(m))
    n2._ship_state = lambda cfg: st
    n2.startup_check()
    assert len(sent) == 1


def test_sender_errors_never_raise(tmp_path):
    n, _, _ = make(tmp_path, done_state())

    def boom(*a, **k):
        raise RuntimeError("no")

    n.sender = boom
    assert n.observe(CFG, [A("ready_to_push")]) is not None  # still returns, still recorded


def test_settings_store_preserves_other_keys(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"theme": "dark", "notifications": {"kinds": {"task_done": False, "bogus": True}}}))
    s = NotificationSettingsStore(p)
    got = s.get()
    assert got["enabled"] is True and got["kinds"]["task_done"] is False and "bogus" not in got["kinds"]
    s.update(enabled=False)
    raw = json.loads(p.read_text())
    assert raw["theme"] == "dark" and raw["notifications"]["enabled"] is False
    with pytest.raises(ValueError):
        s.update(kinds={"nope": True})


def test_build_command_variants():
    tn = core_notify.build_command("T", 'say "hi"', open_url="http://u", group="g", terminal_notifier="/bin/tn")
    assert tn == ["/bin/tn", "-title", "T", "-message", 'say "hi"', "-open", "http://u", "-group", "g",
                  "-sound", "Glass"]
    osa = core_notify.build_command("T", 'say "hi"')
    assert osa[0] == "osascript" and 'display notification "say \\"hi\\"" with title "T"' in osa[2]
    assert 'sound name "Glass"' in osa[2]
    assert core_notify.macos_notify("T", "m") is False  # TANAYOS_NOTIFY=0 in tests


# ------------------------------------------------------------------ API
def test_settings_endpoints(client, env):
    orch = client.app.state.orch
    sent = []
    orch.notifier.sender = lambda t, m, **k: sent.append((t, m, k))
    r = client.get("/api/settings/notifications").json()
    assert r["enabled"] is True and set(r["kinds"]) == {"needs_answer", "needs_work", "needs_confirmation",
                                                         "checks_failed", "agent_failed", "ready_to_push", "task_done"}
    r = client.put("/api/settings/notifications", json={"kinds": {"task_done": False}}).json()
    assert r["kinds"]["task_done"] is False and r["enabled"] is True
    r = client.put("/api/settings/notifications", json={"enabled": False}).json()
    assert r["enabled"] is False and r["kinds"]["task_done"] is False
    assert json.loads((env["data"] / "settings.json").read_text())["notifications"]["enabled"] is False
    assert client.put("/api/settings/notifications", json={"kinds": {"bogus": True}}).status_code == 422
    assert sent == []  # nothing is sent unless asked
    r = client.post("/api/settings/notifications/test").json()
    assert r["sent"] is True and len(sent) == 1 and sent[0][0] == "TanayOS · Test"


def test_finished_run_notifies_once(ship_env, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_FINAL", "Fixed the score card.\n\nWhich table do you mean: drills or practice_runs?")
    c, _ = make_client(ship_env)
    orch = c.app.state.orch
    sent = []
    orch.notifier.sender = lambda t, m, **k: sent.append((t, m, k))
    try:
        assert c.post("/api/agents", json={"project_id": "shipdemo", "prompt": "fix the score"}).status_code == 200
        wait_for(lambda: c.get("/api/projects/shipdemo/ship").json()["stage"] == "ready_to_push")
        wait_for(lambda: sent)
        c.get("/api/projects/shipdemo/attention")
        assert len(sent) == 1, sent
        title, msg, kw = sent[0]
        assert title == "TanayOS · ShipDemo"
        assert msg == "Claude has a question for you: Which table do you mean: drills or practice_runs?"
        assert kw["open_url"].endswith("/projects/shipdemo") and kw["group"] == "tanayos-shipdemo"
        # clearing / refreshing doesn't re-notify
        c.post("/api/projects/shipdemo/attention/clear", json={"kind": "needs_answer"})
        assert len(sent) == 1
    finally:
        c.__exit__(None, None, None)
