"""Fake `claude` CLI for tests. Never calls any API. Behaviour via FAKE_CLAUDE_MODE."""
import json
import os
import signal
import sys
import time

mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
if "--help" in sys.argv:
    print("Usage: claude [options]  --permission-mode  --allowedTools")  # no --permission-prompts
    sys.exit(0)
argv_file = os.environ.get("FAKE_CLAUDE_ARGV")
if argv_file:
    with open(argv_file, "w") as f:
        json.dump({"argv": sys.argv[1:], "cwd": os.getcwd(), "isatty": sys.stdout.isatty()}, f)


def emit(obj):
    print(json.dumps(obj), flush=True)


emit({"type": "system", "subtype": "init", "session_id": "sess-1", "model": "fake-model",
      "cwd": os.getcwd(), "permissionMode": "acceptEdits", "tools": ["Read", "Edit"]})

def emit_plan():
    """TodoWrite + subagent (Task/Agent) lines in the shapes real Claude Code emits."""
    emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": "todo1", "name": "TodoWrite", "input": {"todos": [
            {"content": "Fix countdown", "status": "in_progress", "activeForm": "Fixing countdown"},
            {"content": "Fix AI car spawn", "status": "pending", "activeForm": "Fixing spawn"},
            {"content": "Run tests", "status": "pending", "activeForm": "Running tests"}]}}]}})
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "todo1", "content": "Todos have been modified successfully"}]}})
    emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": "sub1", "name": "Task", "input": {
            "description": "Investigate countdown", "prompt": "Look at the countdown", "subagent_type": "general-purpose"}},
        {"type": "tool_use", "id": "sub2", "name": "Agent", "input": {"prompt": "Check the renderer\nin detail"}}]}})
    # messages from inside subagent sub1: count as tool calls, never as top-level subagents
    emit({"type": "assistant", "parent_tool_use_id": "sub1", "message": {"content": [
        {"type": "tool_use", "id": "n1", "name": "Read", "input": {"file_path": os.getcwd() + "/visualization/server.py"}},
        {"type": "tool_use", "id": "n2", "name": "Task", "input": {"description": "nested helper"}}]}})
    emit({"type": "user", "parent_tool_use_id": "sub1", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "n2", "content": "nested done"}]}})
    emit({"type": "user", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "sub1", "content": [{"type": "text", "text": "found it"}]},
        {"type": "tool_result", "tool_use_id": "sub2", "content": "renderer crashed", "is_error": True}]}})
    for i in range(int(os.environ.get("FAKE_CLAUDE_BURST", "0"))):
        emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
            {"type": "tool_use", "id": f"b{i}", "name": "Edit", "input": {"file_path": os.getcwd() + f"/f{i}.py"}}]}})
    emit({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": "todo2", "name": "TodoWrite", "input": {"todos": [
            {"content": "Fix countdown", "status": "completed"},
            {"content": "Fix AI car spawn", "status": "completed"},
            {"content": "Run tests", "status": "in_progress"}]}}]}})


def final_text(default):
    default = os.environ.get("FAKE_CLAUDE_FINAL", default)
    rep = os.environ.get("FAKE_CLAUDE_REPORT")
    if not rep:
        return default
    return default + "\n\n```ship-report\n" + rep + "\n```\n"


if mode == "ok":
    if os.environ.get("FAKE_CLAUDE_PLAN"):
        emit_plan()
    emit({"type": "assistant", "message": {"id": "m1", "content": [
        {"type": "text", "text": "I'll create the file."},
        {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": "hello.txt", "content": "hi"}},
        {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "pytest -q"}}]}})
    with open("hello.txt", "a") as f:
        f.write("hi\n")
    if os.path.exists("README.md"):
        with open("README.md", "a") as f:
            f.write("changed by agent\n")
    if os.environ.get("FAKE_CLAUDE_DELAY"):
        time.sleep(float(os.environ["FAKE_CLAUDE_DELAY"]))
    if os.environ.get("FAKE_CLAUDE_COMMIT"):  # local commit only; the fake never pushes
        import subprocess
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "fake agent commit"], check=True)
    emit({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "File created"},
        {"type": "tool_result", "tool_use_id": "t2", "content": "3 passed\nall good"}]}})
    print("\x1b[33mplain non-json line\x1b[0m", flush=True)
    emit({"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "Created hello.txt."}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": final_text("Created hello.txt."),
          "total_cost_usd": 0.0123, "num_turns": 2, "duration_ms": 1500,
          "usage": {"input_tokens": 10, "output_tokens": 20}, "session_id": "sess-1"})
    sys.exit(0)
elif mode == "linger":
    # prints its final result, then stays alive (like a session that left `npm run dev` running)
    emit({"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "Started the server."}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "Server is up."})
    while True:
        time.sleep(0.1)
elif mode == "fail":
    print("boom: something broke", file=sys.stderr, flush=True)
    sys.exit(3)
elif mode == "sleep":
    while True:
        time.sleep(0.1)
elif mode == "ignore_term":
    signal.signal(signal.SIGTERM, lambda *a: None)
    while True:
        time.sleep(0.1)
elif mode == "echo":
    line = sys.stdin.readline()
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": "got:" + line.strip()}]}})
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "echoed"})
    sys.exit(0)
