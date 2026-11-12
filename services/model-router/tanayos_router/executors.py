"""Execution engines: free-stack APIs (Gemini / Groq / Codestral) and headless Codex CLI."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .gemini import GeminiClient, GeminiError
from .key_manager import KeyManager, is_rate_limited, key_manager
from .settings import Settings, coerce_settings
from .state import RouterState

FREE_STACK_MODELS = ("gemini_flash", "groq_llama_70b", "codestral")

GROQ_MODEL = "llama-3.3-70b-versatile"
MISTRAL_MODEL = "codestral-latest"
GEMINI_EXEC_MODEL = "gemini-2.5-flash"


@dataclass
class ExecutionResult:
    ok: bool
    provider: str
    model: str
    text: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    error: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    def unified(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "provider": self.provider,
            "model": self.model,
            "text": self.text,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "exit_code": self.exit_code,
            "error": self.error,
        }


def run_free_stack(
    target_model: str,
    prompt: str,
    path: str | os.PathLike[str] | None = None,
    *,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> ExecutionResult:
    """Map `gemini_flash` / `groq_llama_70b` / `codestral` to the matching API wrapper."""
    model = (target_model or "gemini_flash").strip()
    if model not in FREE_STACK_MODELS:
        model = "gemini_flash"
    cwd = str(Path(path).expanduser()) if path else os.getcwd()
    body = _exec_prompt(prompt, cwd)
    s = coerce_settings(settings)
    if model == "gemini_flash":
        return _run_gemini(body, s, transport=transport)
    if model == "groq_llama_70b":
        return _run_openai_compat(
            provider="groq",
            model=GROQ_MODEL,
            url="https://api.groq.com/openai/v1/chat/completions",
            key_prefix="GROQ_API_KEY",
            prompt=body,
            settings=s,
            transport=transport,
        )
    return _run_openai_compat(
        provider="mistral",
        model=MISTRAL_MODEL,
        url="https://api.mistral.ai/v1/chat/completions",
        key_prefix="MISTRAL_API_KEY",
        prompt=body,
        settings=s,
        transport=transport,
        extra_headers={"Accept": "application/json"},
    )


def run_codex_priority(
    prompt: str,
    path: str | os.PathLike[str] | None = None,
    *,
    timeout: float | None = None,
    runner: Any = None,
) -> ExecutionResult:
    """Non-interactive Codex CLI: `codex exec <prompt> --path <path>`."""
    cwd = str(Path(path).expanduser().resolve()) if path else os.getcwd()
    cmd = ["codex", "exec", prompt, "--path", cwd]
    run = runner or subprocess.run
    try:
        completed = run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return ExecutionResult(
            ok=False, provider="codex", model="codex", text="", stdout="",
            stderr="codex CLI not found on PATH", error="codex CLI not found on PATH", exit_code=127,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or "codex exec timed out"
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return ExecutionResult(
            ok=False, provider="codex", model="codex", text=out.strip(),
            stdout=out, stderr=err, error=err, exit_code=None,
        )
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    code = int(completed.returncode or 0)
    text = stdout.strip() or stderr.strip()
    return ExecutionResult(
        ok=code == 0,
        provider="codex",
        model="codex",
        text=text,
        stdout=stdout,
        stderr=stderr,
        exit_code=code,
        error=None if code == 0 else (stderr.strip() or f"codex exit {code}"),
    )


def _exec_prompt(prompt: str, path: str) -> str:
    return (
        f"You are a coding agent working in `{path}`.\n"
        "Prefer a single-file or tightly scoped change. Return the solution or patch in full.\n\n"
        f"{prompt}"
    )


def _run_gemini(prompt: str, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> ExecutionResult:
    import asyncio

    client = GeminiClient(settings, RouterState(settings.state_file, settings.gemini_daily_limit), transport=transport)

    async def _go() -> ExecutionResult:
        try:
            res = await client.generate(prompt, max_output_tokens=8192)
        except GeminiError as exc:
            return ExecutionResult(
                ok=False, provider="gemini", model=GEMINI_EXEC_MODEL, text="", error=str(exc),
            )
        return ExecutionResult(
            ok=True, provider="gemini", model=res.model or GEMINI_EXEC_MODEL,
            text=res.text, stdout=res.text,
        )

    try:
        return asyncio.run(_go())
    except RuntimeError:
        loop = asyncio.get_event_loop()
        return loop.run_until_complete(_go())


def _run_openai_compat(
    *,
    provider: str,
    model: str,
    url: str,
    key_prefix: str,
    prompt: str,
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
    extra_headers: dict[str, str] | None = None,
) -> ExecutionResult:
    rot = key_manager(key_prefix, settings.env if getattr(settings, "env", None) else None)
    if not rot.configured() and not rot.keys:
        rot = KeyManager(key_prefix, keys=_keys_from_settings(settings, key_prefix))
    if not rot.configured():
        return ExecutionResult(
            ok=False, provider=provider, model=model, text="",
            error=f"{key_prefix} not set",
        )

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
    }
    last_err = "request failed"
    n = max(len(rot.keys), 1)
    for _ in range(n):
        key = rot.current()
        if not key:
            break
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        try:
            with httpx.Client(transport=transport, timeout=httpx.Timeout(120.0, connect=5.0)) as c:
                resp = c.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            last_err = repr(exc)
            if is_rate_limited(exc) and rot.rotate(exhausted=True):
                continue
            return ExecutionResult(ok=False, provider=provider, model=model, text="", error=last_err)
        if resp.status_code == 429:
            last_err = f"HTTP 429 {resp.text[:200]}"
            if rot.rotate(exhausted=True):
                continue
            return ExecutionResult(ok=False, provider=provider, model=model, text="", error=last_err)
        if resp.status_code >= 400:
            return ExecutionResult(
                ok=False, provider=provider, model=model, text="",
                error=f"HTTP {resp.status_code} {resp.text[:300]}",
            )
        try:
            data = resp.json()
        except ValueError:
            return ExecutionResult(ok=False, provider=provider, model=model, text="", error="non-JSON response")
        text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        return ExecutionResult(ok=True, provider=provider, model=model, text=text, stdout=text)
    return ExecutionResult(ok=False, provider=provider, model=model, text="", error=last_err)


def _keys_from_settings(settings: Settings, prefix: str) -> list[str]:
    env = getattr(settings, "env", None) or {}
    if env:
        from .key_manager import collect_keys
        return collect_keys(prefix, env)
    attr = {
        "GEMINI_API_KEY": "gemini_api_keys",
        "GROQ_API_KEY": "groq_api_keys",
        "MISTRAL_API_KEY": "mistral_api_keys",
    }.get(prefix)
    if attr:
        return list(getattr(settings, attr, []) or [])
    return []
