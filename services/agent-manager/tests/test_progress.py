import asyncio
import json

from tanayos_agents.manager import strip_ship_report
from tanayos_agents.progress import MAJOR, MINOR, NONE, ProgressTracker
from test_manager import make, project, wait_done


def tu(id_, name, inp, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"content": [{"type": "tool_use", "id": id_, "name": name, "input": inp}]}}


def tr(id_, content="ok", is_error=False, parent=None, tool_use_result=None):
    ev = {"type": "user", "parent_tool_use_id": parent, "message": {"content": [
        {"type": "tool_result", "tool_use_id": id_, "content": content, "is_error": is_error}]}}
    if tool_use_result is not None:
        ev["tool_use_result"] = tool_use_result
    return ev


def test_todowrite_and_subagents():
    t = ProgressTracker()
    assert t.feed({"type": "system", "subtype": "init", "cwd": "/repo"}) == NONE
    assert t.progress.percent is None
    assert t.feed(tu("e1", "Edit", {"file_path": "/repo/visualization/server.py"})) == MINOR
    assert t.progress.current == "Editing visualization/server.py"
    assert t.feed(tu("t1", "TodoWrite", {"todos": [
        {"content": "A", "status": "completed"}, {"content": "B", "status": "in_progress"},
        {"content": "C", "status": "weird"}, "D"]})) == MAJOR
    p = t.progress
    assert (p.done, p.total, p.percent, p.current) == (1, 4, 25.0, "B")
    assert [x.status for x in p.todos] == ["completed", "in_progress", "pending", "pending"]

    assert t.feed(tu("s1", "Task", {"description": "Investigate countdown", "prompt": "long"})) == MAJOR
    assert t.feed(tu("s2", "Agent", {"prompt": "Check renderer\nsecond line"})) == MAJOR
    # nested calls inside a subagent: tool_calls only
    assert t.feed(tu("n1", "Task", {"description": "nested"}, parent="s1")) == MINOR
    assert t.feed(tu("n2", "TodoWrite", {"todos": []}, parent="s1")) == MINOR
    assert t.feed(tr("n1", parent="s1")) == NONE
    assert [s.id for s in p.subagents] == ["s1", "s2"] and p.total == 4
    assert p.subagents[1].description == "Check renderer"
    assert t.feed(tr("s1", [{"type": "text", "text": "done"}])) == MAJOR
    assert t.feed(tr("s2", "boom", is_error=True)) == MAJOR
    assert [s.status for s in p.subagents] == ["completed", "failed"]
    assert p.subagents[0].finished_at is not None
    assert t.feed(tr("s1")) == NONE  # duplicate result ignored
    assert p.tool_calls == 6


def test_task_tools_and_background_subagent():
    t = ProgressTracker()
    t.feed(tu("c1", "TaskCreate", {"subject": "Fix countdown", "description": "x"}))
    t.feed(tr("c1", "Task #1 created successfully: Fix countdown"))
    t.feed(tu("c2", "TaskCreate", {"subject": "Fix spawn"}))
    t.feed(tr("c2", "created", tool_use_result={"task": {"id": "7", "subject": "Fix spawn"}}))
    t.feed(tu("c3", "TaskCreate", {"subject": "Throwaway"}))  # result never seen -> id falls back to position
    p = t.progress
    assert p.total == 3 and p.percent == 0.0
    assert t.feed(tu("u1", "TaskUpdate", {"taskId": "1", "status": "completed"})) == MAJOR
    assert t.feed(tu("u2", "TaskUpdate", {"taskId": "7", "status": "in_progress"})) == MAJOR
    assert p.current == "Fix spawn"
    assert t.feed(tu("u3", "TaskUpdate", {"taskId": "3", "status": "deleted"})) == MAJOR
    assert t.feed(tu("u4", "TaskUpdate", {"taskId": "99", "status": "completed"})) == MINOR
    assert (p.done, p.total, p.percent) == (1, 2, 50.0)

    t.feed(tu("bg", "Agent", {"description": "bg work", "run_in_background": True}))
    t.feed(tr("bg", "Async agent launched"))
    assert p.subagents[0].status == "running"
    assert t.feed({"type": "system", "subtype": "task_notification", "tool_use_id": "bg", "status": "completed"}) == MAJOR
    assert p.subagents[0].status == "completed"
    t.feed(tu("bg2", "Agent", {"description": "never finishes", "run_in_background": True}))
    assert t.feed({"type": "result", "subtype": "success", "is_error": False}) == MAJOR
    assert p.subagents[1].status == "completed"


def test_garbage_is_ignored():
    t = ProgressTracker()
    for line in ["", "plain text", "{not json", "[1,2]", '{"type": "assistant", "message": "x"}',
                 '{"type": "assistant", "message": {"content": [{"type": "tool_use"}]}}',
                 '{"type": "user", "message": {"content": [{"type": "tool_result"}]}}',
                 '{"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "TodoWrite", "input": {"todos": "nope"}}]}}']:
        t.feed_line(line)
    assert t.progress.total == 0 and t.progress.percent is None


def test_strip_ship_report():
    text = 'Fixed two bugs.\n\n```ship-report\n{"summary": "s", "fixed": []}\n```\n'
    assert strip_ship_report(text) == "Fixed two bugs."
    assert strip_ship_report("no block") == "no block"
    assert strip_ship_report('```ship-report\n{"summary": 1}') == "Done (see the report)."  # unterminated


def test_live_progress_events_and_throttle(tmp_path, fake_claude, git_repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", "1")
    monkeypatch.setenv("FAKE_CLAUDE_BURST", "30")
    monkeypatch.setenv("FAKE_CLAUDE_REPORT", json.dumps({"summary": "fixed", "fixed": [{"title": "x"}]}))
    mgr, events = make(tmp_path, fake_claude, monkeypatch, progress_interval_s=30.0)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="fix the race", use_worktree=False)
        a = await wait_done(mgr, a.id)
        assert a.status.value == "COMPLETED", a.summary
        p = a.progress
        assert (p.done, p.total, p.percent, p.current) == (2, 3, 66.7, "Run tests")
        assert [(s.id, s.status) for s in p.subagents] == [("sub1", "completed"), ("sub2", "failed")]
        assert p.subagents[0].description == "Investigate countdown"
        assert p.subagents[1].description == "Check the renderer"
        assert p.tool_calls == 1 + 2 + 2 + 30 + 1 + 2

        prog = [e for e in events if e.type == "agent.progress"]
        # 30+ minor tool calls inside one throttle window -> only the todo/subagent changes + final flush
        assert 4 <= len(prog) <= 8, [e.data.get("current") for e in prog]
        assert prog[0].data["total"] == 3 and prog[0].data["percent"] == 0.0
        assert prog[-1].data == p.model_dump(mode="json")
        assert all(e.agent_id == a.id for e in prog)

        # summary has the ship-report block stripped; raw result is on the completed event
        assert a.summary == "Created hello.txt."
        done = next(e for e in events if e.type == "agent.completed")
        assert done.data["summary"] == "Created hello.txt." and "```ship-report" in done.data["result"]

        assert mgr.get(a.id).progress.total == 3 and mgr.list()[0].progress.done == 2
        state = json.loads((tmp_path / "data" / "agents" / "state.json").read_text())
        assert state["agents"][0]["agent"]["progress"]["done"] == 2

    asyncio.run(main())


def test_minor_updates_publish_when_interval_elapsed(tmp_path, fake_claude, git_repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", "1")
    monkeypatch.setenv("FAKE_CLAUDE_BURST", "5")
    mgr, events = make(tmp_path, fake_claude, monkeypatch, progress_interval_s=0.0)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="x", use_worktree=False)
        await wait_done(mgr, a.id)
        prog = [e for e in events if e.type == "agent.progress"]
        assert len(prog) >= 5 + 5  # every tool call publishes when not throttled
        assert len({e.data["tool_calls"] for e in prog}) >= 10
        assert prog[0].data["current"] == "Fix countdown"  # in_progress todo beats tool activity

    asyncio.run(main())


def test_workspace_note_in_prompt_and_progress_reset_on_restart(tmp_path, fake_claude, git_repo, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", "1")
    mgr, events = make(tmp_path, fake_claude, monkeypatch)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="do it", use_worktree=False,
                            workspace_note="Write a todo list first.")
        await wait_done(mgr, a.id)
        args = json.loads((tmp_path / "argv.json").read_text())["argv"]
        prompt = args[-1]
        assert "## Workspace" in prompt and "Write a todo list first." in prompt
        assert prompt.index("Write a todo list first.") < prompt.index("## Task")
        monkeypatch.delenv("FAKE_CLAUDE_PLAN")
        await mgr.restart(a.id)
        a = await wait_done(mgr, a.id)
        assert a.progress.total == 0 and a.progress.subagents == []

    asyncio.run(main())
