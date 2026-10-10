"""Who writes the weekly summary: Claude Code CLI in print mode with NO tools (quality) → Gemini (free tier, if
allowed) → local qwen via Ollama. Every attempt is recorded so the summary says which model wrote it.

Claude is run as: claude -p --output-format json --permission-mode default --allowedTools "" --tools ""
--strict-mcp-config --no-session-persistence [--model M], prompt on stdin, cwd = a scratch dir (no CLAUDE.md)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Any

from tanayos_core.models import UsageRecord

log = logging.getLogger("tanayos.briefing.writers")

CLAUDE_TIMEOUT_S = 600.0
GEMINI_MAX_TOKENS = 8192
LOCAL_MAX_TOKENS = 3000
LOCAL_TIMEOUT_S = 600.0
SYSTEM = ("You are a precise technical writer helping a software engineering student prepare for interviews. "
          "Write only from the facts provided. Output markdown only.")


@dataclass
class WriterResult:
    text: str
    provider: str  # claude | gemini | local | facts
    model: str = ""
    cost_usd: float | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    attempts: list[str] = field(default_factory=list)
    prompt_chars: int = 0


async def _exec(argv: list[str], stdin: str, cwd: str, timeout: float, env: dict[str, str]) -> tuple[int, str, str]:
    """Run a process (patched in tests — never runs the real CLI there)."""
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, cwd=cwd, env=env)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin.encode()), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def claude_argv(claude_bin: str, model: str = "") -> list[str]:
    argv = [claude_bin, "-p", "--output-format", "json", "--permission-mode", "default",
            "--allowedTools", "", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    if model:
        argv += ["--model", model]
    return argv


def _claude_bin(orch) -> str | None:
    b = getattr(orch.settings, "claude_bin", None) or "claude"
    found = shutil.which(b)
    if found:
        return found
    for p in (os.path.expanduser("~/.local/bin/claude"), os.path.expanduser("~/.claude/local/claude"),
              "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if os.access(p, os.X_OK):
            return p
    return None


async def _claude_too_busy(orch, limit_pct: float) -> str | None:
    """Don't burn the user's Claude window on a summary when it's nearly full."""
    if limit_pct >= 100:
        return None
    try:
        snap = await orch.claude_snapshot()
        for w in snap.windows:
            if w.window == "5h" and float(w.percent or 0) >= limit_pct:
                return f"Claude 5h window at {w.percent:.0f}% (limit {limit_pct:.0f}%)"
    except Exception:
        pass
    return None


async def try_claude(orch, prompt: str, cfg: dict, timeout_s: float, attempts: list[str]) -> WriterResult | None:
    binary = _claude_bin(orch)
    if not binary:
        attempts.append("claude: CLI not found")
        return None
    busy = await _claude_too_busy(orch, float(cfg.get("skip_claude_above_percent", 90)))
    if busy:
        attempts.append(f"claude: skipped ({busy})")
        return None
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT")}
    full = f"{SYSTEM}\n\n{prompt}"
    try:
        with tempfile.TemporaryDirectory(prefix="tanayos-summary-") as cwd:
            code, out, err = await _exec(claude_argv(binary, cfg.get("claude_model") or ""), full, cwd, timeout_s, env)
    except asyncio.TimeoutError:
        attempts.append(f"claude: timed out after {timeout_s:.0f}s")
        return None
    except Exception as exc:
        attempts.append(f"claude: {exc!r}")
        return None
    try:
        data = json.loads(out.strip().splitlines()[-1] if out.strip() else "{}")
    except (ValueError, IndexError):
        data = {}
    text = str(data.get("result") or "").strip()
    if code != 0 or data.get("is_error") or not text:
        attempts.append(f"claude: exit {code} {(data.get('result') or err or out)[:200]!r}")
        return None
    models = list((data.get("modelUsage") or {}).keys())
    usage = data.get("usage") or {}
    res = WriterResult(text=text, provider="claude", model=", ".join(models) or (cfg.get("claude_model") or "claude"),
                       cost_usd=data.get("total_cost_usd"),
                       input_tokens=int(usage.get("input_tokens") or 0) + int(usage.get("cache_creation_input_tokens") or 0)
                       + int(usage.get("cache_read_input_tokens") or 0),
                       output_tokens=int(usage.get("output_tokens") or 0))
    await _record(orch, "claude_code", res)
    return res


async def try_gemini(orch, prompt: str, cfg: dict, attempts: list[str]) -> WriterResult | None:
    if not cfg.get("allow_gemini", True):
        attempts.append("gemini: disabled in settings")
        return None
    g = getattr(getattr(orch, "answerer", None), "gemini", None)
    if g is None or not hasattr(g, "generate"):
        attempts.append("gemini: not loaded")
        return None
    try:
        if hasattr(g, "available") and not g.available():
            attempts.append("gemini: " + (g.unavailable_reason() if hasattr(g, "unavailable_reason") else "unavailable"))
            return None
        r = await g.generate(prompt, SYSTEM, max_output_tokens=GEMINI_MAX_TOKENS)
    except Exception as exc:
        attempts.append(f"gemini: {exc}")
        return None
    res = WriterResult(text=(r.text or "").strip(), provider="gemini", model=r.model,
                       input_tokens=r.input_tokens, output_tokens=r.output_tokens)
    if not res.text:
        attempts.append("gemini: empty")
        return None
    await _record(orch, "gemini", res)
    return res


async def try_local(orch, prompt: str, attempts: list[str], timeout_s: float = LOCAL_TIMEOUT_S) -> WriterResult | None:
    local = getattr(getattr(orch, "answerer", None), "local", None)
    if local is None or not hasattr(local, "chat"):
        attempts.append("local: not loaded")
        return None
    try:
        r = await local.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}],
                             num_predict=LOCAL_MAX_TOKENS, timeout=timeout_s, temperature=0.3)
    except Exception as exc:
        attempts.append(f"local: {exc!r}")
        return None
    res = WriterResult(text=(r.text or "").strip(), provider="local", model=r.model,
                       input_tokens=r.input_tokens, output_tokens=r.output_tokens, cost_usd=0.0)
    if not res.text:
        attempts.append("local: empty")
        return None
    await _record(orch, "ollama", res)
    return res


async def _record(orch, provider: str, res: WriterResult) -> None:
    try:
        await orch.usage_sink(UsageRecord(provider=provider, model=res.model or provider, kind="summary",
                                          input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                                          cost_usd=res.cost_usd))
    except Exception as exc:
        log.info("could not record summary usage: %r", exc)


async def write(orch, prompt: str, cfg: dict, *, timeout_s: float = CLAUDE_TIMEOUT_S) -> WriterResult:
    """Run the chain per `cfg["writer"]` (auto = claude → gemini → local). Empty text + provider "facts" when every
    writer failed (the caller renders the facts-only version)."""
    order = {"auto": ["claude", "gemini", "local"], "claude": ["claude", "gemini", "local"],
             "gemini": ["gemini", "local"], "local": ["local"], "facts": []}.get(cfg.get("writer", "auto"),
                                                                                  ["claude", "gemini", "local"])
    attempts: list[str] = []
    for name in order:
        if name == "claude":
            r = await try_claude(orch, prompt, cfg, timeout_s, attempts)
        elif name == "gemini":
            r = await try_gemini(orch, prompt, cfg, attempts)
        else:
            r = await try_local(orch, prompt, attempts, timeout_s=min(timeout_s, LOCAL_TIMEOUT_S))
        if r is not None:
            r.attempts = attempts
            r.prompt_chars = len(prompt)
            return r
    return WriterResult(text="", provider="facts", attempts=attempts, prompt_chars=len(prompt))


__all__ = ["WriterResult", "write", "claude_argv"]
