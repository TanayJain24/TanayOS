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

if mode == "ok":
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
    emit({"type": "result", "subtype": "success", "is_error": False, "result": "Created hello.txt.",
          "total_cost_usd": 0.0123, "num_turns": 2, "duration_ms": 1500,
          "usage": {"input_tokens": 10, "output_tokens": 20}, "session_id": "sess-1"})
    sys.exit(0)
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
