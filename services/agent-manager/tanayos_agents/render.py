"""Render Claude Code `--output-format stream-json` lines into terminal-ish text (ANSI, CRLF)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

RESET = "\x1b[0m"
DIM = "\x1b[2m"
BOLD = "\x1b[1m"
RED = "\x1b[31m"
GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
CYAN = "\x1b[36m"
MAGENTA = "\x1b[35m"


def crlf(text: str) -> str:
    """xterm.js wants \r\n line endings."""
    return text.replace("\r\n", "\n").replace("\n", "\r\n")


def _short(s: Any, n: int = 160) -> str:
    s = str(s).replace("\n", " ⏎ ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _rel(path: Any, cwd: str | None) -> Any:
    if isinstance(path, str) and cwd and path.startswith(cwd.rstrip("/") + "/"):
        return path[len(cwd.rstrip("/")) + 1:]
    return path


def _tool_line(name: str, inp: dict, cwd: str | None = None) -> str:
    inp = inp or {}
    path = _rel(inp.get("file_path") or inp.get("notebook_path") or inp.get("path"), cwd)
    if name == "Read":
        return f"> Reading file {path}"
    if name in ("Edit", "MultiEdit", "NotebookEdit"):
        return f"> Editing {path}"
    if name == "Write":
        return f"> Writing {path}"
    if name == "Bash":
        desc = inp.get("description")
        return f"> Running: {_short(inp.get('command', ''), 200)}" + (f"  {DIM}# {desc}{RESET}{CYAN}" if desc else "")
    if name == "Glob":
        return f"> Glob {inp.get('pattern', '')}" + (f" in {path}" if path else "")
    if name == "Grep":
        return f"> Grep {_short(inp.get('pattern', ''), 80)}" + (f" in {path}" if path else "")
    if name == "TodoWrite":
        todos = inp.get("todos") or []
        lines = ["> Todo list:"]
        for t in todos:
            mark = {"completed": "[x]", "in_progress": "[~]"}.get(t.get("status"), "[ ]")
            lines.append(f"    {mark} {t.get('content', '')}")
        return "\n".join(lines)
    if name in ("Task", "Agent"):
        return f"> Subagent: {_short(inp.get('description') or inp.get('prompt', ''), 120)}"
    if name in ("WebFetch", "WebSearch"):
        return f"> {name} {_short(inp.get('url') or inp.get('query', ''), 120)}"
    return f"> {name} {_short(json.dumps(inp, ensure_ascii=False), 120)}"


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


@dataclass
class StreamRenderer:
    """Stateful: remembers the final `result` event and the init info."""
    result: dict | None = None
    session_id: str | None = None
    model: str | None = None
    tool_names: dict[str, str] = field(default_factory=dict)
    last_text: str = ""
    cwd: str | None = None

    def render_line(self, line: str) -> str:
        """Return rendered text (CRLF, may be '') for one raw output line."""
        s = line.strip()
        if not s:
            return ""
        if not s.startswith("{"):
            return crlf(line.rstrip("\r\n") + "\n")  # stderr / plain text passes through
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            return crlf(line.rstrip("\r\n") + "\n")
        if not isinstance(ev, dict):
            return ""
        return crlf(self.render_event(ev))

    def render_event(self, ev: dict) -> str:
        t = ev.get("type")
        if t == "system":
            if ev.get("subtype") == "init":
                self.session_id = ev.get("session_id")
                self.model = ev.get("model")
                self.cwd = ev.get("cwd") or None
                return (f"{DIM}● Claude Code session {self.session_id or '?'} · model {self.model or '?'}"
                        f" · {ev.get('permissionMode', '')} · cwd {ev.get('cwd', '')}{RESET}\n")
            return ""
        if t == "assistant":
            out = []
            for block in (ev.get("message") or {}).get("content") or []:
                bt = block.get("type")
                if bt == "text" and block.get("text", "").strip():
                    self.last_text = block["text"].strip()
                    out.append(block["text"].rstrip() + "\n")
                elif bt == "tool_use":
                    self.tool_names[block.get("id", "")] = block.get("name", "")
                    out.append(f"{CYAN}{_tool_line(block.get('name', '?'), block.get('input') or {}, self.cwd)}{RESET}\n")
                elif bt == "thinking":
                    pass  # not shown
            return "".join(out)
        if t == "user":
            out = []
            content = (ev.get("message") or {}).get("content")
            if isinstance(content, list):
                for block in content:
                    if block.get("type") != "tool_result":
                        continue
                    text = _result_text(block.get("content"))
                    if block.get("is_error"):
                        out.append(f"{RED}  ⎿ error: {_short(text, 300)}{RESET}\n")
                    else:
                        n = len(text.splitlines())
                        first = _short(text.strip().splitlines()[0].replace((self.cwd or "\0").rstrip("/") + "/", ""), 100) if text.strip() else "(no output)"
                        more = f" (+{n - 1} lines)" if n > 1 else ""
                        out.append(f"{DIM}  ⎿ {first}{more}{RESET}\n")
            return "".join(out)
        if t == "result":
            self.result = ev
            ok = not ev.get("is_error") and ev.get("subtype") == "success"
            color = GREEN if ok else RED
            cost = ev.get("total_cost_usd")
            meta = []
            if ev.get("num_turns") is not None:
                meta.append(f"{ev['num_turns']} turns")
            if ev.get("duration_ms") is not None:
                meta.append(f"{ev['duration_ms'] / 1000:.1f}s")
            if cost is not None:
                meta.append(f"${cost:.4f}")
            denials = ev.get("permission_denials") or []
            text = (ev.get("result") or "").rstrip()
            s = f"\n{color}{BOLD}{'✓ Done' if ok else '✗ ' + str(ev.get('subtype', 'error'))}{RESET}"
            s += f" {DIM}({', '.join(meta)}){RESET}\n" if meta else "\n"
            if denials:
                names = sorted({d.get("tool_name", "?") for d in denials if isinstance(d, dict)})
                s += f"{YELLOW}! {len(denials)} permission denial(s): {', '.join(names)}{RESET}\n"
            if text and text.strip() != self.last_text:
                s += text + "\n"
            return s
        return ""
