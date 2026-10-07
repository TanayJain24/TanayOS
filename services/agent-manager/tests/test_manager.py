import asyncio
import json
from pathlib import Path

import pytest

from tanayos_agents import AgentConflictError, AgentError, AgentSettings, build_agent_manager
from tanayos_core import AgentStatus, EventBus, ProjectConfig
from conftest import git


def make(tmp_path, fake_claude, monkeypatch, mode="ok", **kw):
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    monkeypatch.setenv("FAKE_CLAUDE_ARGV", str(tmp_path / "argv.json"))
    settings = AgentSettings(claude_bin=str(fake_claude), stop_grace_s=kw.pop("grace", 5.0), **kw)
    bus = EventBus()
    events = []

    async def h(e):
        events.append(e)

    bus.subscribe(h)
    mgr = build_agent_manager(bus, tmp_path / "data", settings)
    return mgr, events


async def wait_done(mgr, agent_id, timeout=15):
    for _ in range(int(timeout / 0.05)):
        if mgr.get(agent_id).status in (AgentStatus.COMPLETED, AgentStatus.FAILED, AgentStatus.STOPPED) \
                and agent_id not in mgr._runs:
            await asyncio.sleep(0.05)  # let event handler tasks run
            return mgr.get(agent_id)
        await asyncio.sleep(0.05)
    raise AssertionError("agent did not finish")


async def wait_for(pred, timeout=10):
    for _ in range(int(timeout / 0.05)):
        if pred():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not met")


def project(path, pid="proj"):
    return ProjectConfig(id=pid, name=pid, path=str(path))


def test_lifecycle_in_worktree(tmp_path, fake_claude, git_repo, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="Create hello.txt please",
                            task_id="task-1", skill_context="Use pytest.")
        assert a.status == AgentStatus.RUNNING
        assert a.worktree_path and Path(a.worktree_path).parent.name == "myrepo-wt"
        assert a.git_branch == "create-hello-txt-please"  # plain slug, no TanayOS branding
        assert Path(a.worktree_path).name == a.git_branch
        a = await wait_done(mgr, a.id)
        assert a.status == AgentStatus.COMPLETED, a.summary
        assert a.exit_code == 0
        assert a.summary == "Created hello.txt."
        # file was created in the worktree, not the original repo
        assert (Path(a.worktree_path) / "hello.txt").exists()
        assert not (git_repo / "hello.txt").exists()

        types = [e.type for e in events if e.agent_id == a.id]
        statuses = [e.data["status"] for e in events if e.type == "agent.status"]
        assert statuses == ["STARTING", "RUNNING", "COMPLETED"]
        assert "agent.started" in types and "agent.completed" in types
        done = next(e for e in events if e.type == "agent.completed")
        assert done.data["summary"] == "Created hello.txt."
        assert done.data["total_cost_usd"] == 0.0123 and done.data["usage"]["output_tokens"] == 20
        assert done.project_id == "proj" and done.task_id == "task-1"

        outs = [e for e in events if e.type == "agent.output"]
        assert [e.data["seq"] for e in outs] == list(range(len(outs)))
        text = "".join(mgr.output(a.id))
        assert "> Writing hello.txt" in text and "> Running: pytest -q" in text
        assert "I'll create the file." in text and "plain non-json line" in text
        assert "\x1b[" in text and "\r\n" in text  # ANSI + CRLF kept
        assert mgr.output(a.id, since=len(outs) - 1) == [outs[-1].data["chunk"]]
        chunks, nxt = mgr.output_page(a.id, 0)
        assert nxt == len(outs)

        log = (tmp_path / "data" / "agents" / f"{a.id}.log").read_text()
        assert "> Writing hello.txt" in log
        raw = (tmp_path / "data" / "agents" / f"{a.id}.raw.jsonl").read_text()
        assert '"type": "result"' in raw

        argv = json.loads((tmp_path / "argv.json").read_text())
        args = argv["argv"]
        assert argv["isatty"] is True
        assert Path(argv["cwd"]).resolve() == Path(a.worktree_path).resolve()
        assert args[:3] == ["-p", "--output-format", "stream-json"] and "--verbose" in args
        assert args[args.index("--permission-mode") + 1] == "acceptEdits"
        assert "--allowedTools" in args and "Bash(pytest *)" in args
        assert not any("dangerously" in x for x in args)
        assert "--permission-prompts" not in args  # fake --help doesn't advertise it
        assert args[-2] == "--"
        assert "## Project context and skills" in args[-1] and "Use pytest." in args[-1]
        assert args[-1].rstrip().endswith("Create hello.txt please")

        d = await mgr.diff(a.id)
        assert "+changed by agent" in d and "hello.txt" in d

        # state persisted
        state = json.loads((tmp_path / "data" / "agents" / "state.json").read_text())
        assert state["agents"][0]["agent"]["status"] == "COMPLETED"

        # cleanup: dirty worktree refused unless forced, then removed (branch kept)
        with pytest.raises(AgentError):
            await mgr.cleanup_worktree(a.id)
        await mgr.cleanup_worktree(a.id, force=True)
        assert not Path(a.worktree_path).exists()
        assert a.git_branch in git(git_repo, "branch")
        assert await mgr.diff(a.id) == ""

    asyncio.run(main())


def test_two_agents_get_separate_worktrees(tmp_path, fake_claude, git_repo, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="sleep", grace=1.0)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="one")
        b = await mgr.start(project=project(git_repo), prompt="two")
        c = await mgr.start(project=project(git_repo), prompt="One!")  # same slug -> suffixed
        assert len({a.worktree_path, b.worktree_path, c.worktree_path}) == 3
        assert (a.git_branch, b.git_branch, c.git_branch) == ("one", "two", "one-2")
        await asyncio.gather(mgr.stop(a.id), mgr.stop(b.id), mgr.stop(c.id))

    asyncio.run(main())


def test_non_git_project_and_conflict(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="sleep", grace=1.0)
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="do it")
        assert a.worktree_path is None and a.git_branch is None
        assert Path(a.working_directory) == plain.resolve()
        with pytest.raises(AgentConflictError):
            await mgr.start(project=project(plain), prompt="again")
        with pytest.raises(AgentError):
            await mgr.cleanup_worktree(a.id)  # still running
        assert await mgr.diff(a.id) == ""
        a = await mgr.stop(a.id)
        assert a.status == AgentStatus.STOPPED
        with pytest.raises(AgentError):
            await mgr.cleanup_worktree(a.id)  # finished but no TanayOS worktree

    asyncio.run(main())


def test_failure_publishes_failed(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="fail")
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        a = await wait_done(mgr, a.id)
        assert a.status == AgentStatus.FAILED and a.exit_code == 3
        failed = [e for e in events if e.type == "agent.failed"]
        assert failed and failed[0].data["exit_code"] == 3
        assert "boom" in "".join(mgr.output(a.id))
        assert "boom" in a.summary

    asyncio.run(main())


def test_stop_sigterm_and_sigkill(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="ignore_term", grace=0.5)
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        await wait_for(lambda: "Claude Code session" in "".join(mgr.output(a.id)))
        a = await mgr.stop(a.id)
        assert a.status == AgentStatus.STOPPED
        assert a.exit_code == -9  # SIGTERM ignored -> SIGKILL after grace
        await asyncio.sleep(0.05)
        statuses = [e.data["status"] for e in events if e.type == "agent.status"]
        assert statuses[-1] == "STOPPED"
        assert not any(e.type in ("agent.completed", "agent.failed") for e in events)

        # restart: new run in the same directory
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
        b = await mgr.restart(a.id)
        assert b.id == a.id and b.status == AgentStatus.RUNNING
        b = await wait_done(mgr, a.id)
        assert b.status == AgentStatus.COMPLETED
        assert "restart" in "".join(mgr.output(a.id))

    asyncio.run(main())


def test_stop_sigterm(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="sleep", grace=5)
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        await wait_for(lambda: "Claude Code session" in "".join(mgr.output(a.id)))
        a = await mgr.stop(a.id)
        assert a.status == AgentStatus.STOPPED and a.exit_code == -15

    asyncio.run(main())


def test_send_input(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="echo")
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        await mgr.send_input(a.id, "hello there\r")
        a = await wait_done(mgr, a.id)
        assert a.status == AgentStatus.COMPLETED
        assert "got:hello there" in "".join(mgr.output(a.id))
        with pytest.raises(AgentError):
            await mgr.send_input(a.id, "late\r")

    asyncio.run(main())


def test_restart_recovery_marks_running_as_stopped(tmp_path, fake_claude, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch, mode="sleep", grace=1.0)
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        await wait_for(lambda: "Claude Code session" in "".join(mgr.output(a.id)))
        # simulate orchestrator crash: a new manager loads state while the old one "died"
        mgr2 = build_agent_manager(EventBus(), tmp_path / "data", mgr.settings)
        b = mgr2.get(a.id)
        assert b.status == AgentStatus.STOPPED and b.process_id is None
        assert "Claude Code session" in "".join(mgr2.output(a.id))  # log tail replayed
        await mgr.stop(a.id)

    asyncio.run(main())


def test_missing_binary_fails(tmp_path, monkeypatch):
    bus = EventBus()
    mgr = build_agent_manager(bus, tmp_path / "data", AgentSettings(claude_bin=str(tmp_path / "nope")))
    plain = tmp_path / "plain"
    plain.mkdir()

    async def main():
        a = await mgr.start(project=project(plain), prompt="x")
        assert a.status == AgentStatus.FAILED and a.exit_code == 127

    asyncio.run(main())


def test_env_settings(monkeypatch):
    monkeypatch.setenv("CLAUDE_ALLOWED_TOOLS", "Read, Bash(npm run *),Edit")
    monkeypatch.setenv("CLAUDE_PERMISSION_MODE", "plan")
    s = AgentSettings.from_env()
    assert s.allowed_tools == ["Read", "Bash(npm run *)", "Edit"] and s.permission_mode == "plan"
    monkeypatch.setenv("CLAUDE_EXTRA_ARGS", "--dangerously-skip-permissions")
    with pytest.raises(ValueError):
        AgentSettings.from_env()
    monkeypatch.delenv("CLAUDE_EXTRA_ARGS")
    monkeypatch.setenv("CLAUDE_PERMISSION_MODE", "bypassPermissions")
    with pytest.raises(ValueError):
        AgentSettings.from_env()


def test_in_place_workspace_note(tmp_path, fake_claude, git_repo, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="tweak readme", use_worktree=False)
        assert a.worktree_path is None
        a = await wait_done(mgr, a.id)
        assert a.status == AgentStatus.COMPLETED, a.summary
        prompt = json.loads((tmp_path / "argv.json").read_text())["argv"][-1]
        branch = git(git_repo, "rev-parse", "--abbrev-ref", "HEAD").strip()
        assert "## Workspace" in prompt and f"current branch (`{branch}`)" in prompt
        assert "Do NOT push" in prompt and "CLAUDE.md" in prompt and "normal commit message" in prompt
        assert "tanayos" not in prompt.lower()
        assert (git_repo / "hello.txt").exists()  # edited in place
        with pytest.raises(AgentError):
            await mgr.cleanup_worktree(a.id)  # not a worktree TanayOS created

    asyncio.run(main())


def test_cleanup_refuses_untracked_or_moved_worktree(tmp_path, fake_claude, git_repo, monkeypatch):
    mgr, events = make(tmp_path, fake_claude, monkeypatch)

    async def main():
        a = await mgr.start(project=project(git_repo), prompt="do it")
        a = await wait_done(mgr, a.id)
        # the recorded branch no longer matches what's checked out there -> refuse
        git(a.worktree_path, "checkout", "-q", "-b", "someone-elses-branch")
        with pytest.raises(AgentError):
            await mgr.cleanup_worktree(a.id, force=True)
        assert Path(a.worktree_path).exists()

    asyncio.run(main())


def test_lingering_process_after_result_counts_as_completed(tmp_path, fake_claude, monkeypatch):
    mgr, _ = make(tmp_path, fake_claude, monkeypatch, mode="linger", result_grace_s=0.5)
    proj = tmp_path / "p"
    proj.mkdir()

    async def main():
        a = await mgr.start(project=ProjectConfig(id="p", name="P", path=str(proj)), prompt="start server",
                            use_worktree=False)
        return await wait_done(mgr, a.id, timeout=10)

    a = asyncio.run(main())
    assert a.status == AgentStatus.COMPLETED and a.summary == "Server is up."
