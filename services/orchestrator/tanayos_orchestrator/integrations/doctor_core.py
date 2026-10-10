"""Doctor core checks + safe fixes. Every system touch goes through PROBES (doctor_probes.Probes) so tests swap in a
fake. A check returns:

    {id, name, group, status: ok|warn|fail, ok: bool, detail, critical: bool, source: "core",
     fix: {label, command?, action: bool} | None}

`fix.action` true means POST /api/integrations/doctor/fix/{id} can do it (non-destructive only: start Ollama, pull a
model, open Docker, send a test notification, back up the DB, restart a crashed dev server, re-test Gemini). Every
other fix is a command / settings path the user runs themselves. Nothing here changes system settings."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .doctor_probes import PROBES as _DEFAULT_PROBES
from .doctor_probes import Probes

log = logging.getLogger("tanayos.doctor")

PROBES: Probes = _DEFAULT_PROBES  # tests: doctor_core.PROBES = FakeProbes()

CRITICAL = {"api", "ollama_running", "claude_cli"}
LABELS = ("com.tanayos.orchestrator", "com.tanayos.web")
GEMINI_TTL_S = 600  # live Gemini test cached 10 min (free tier: every request counts)
OLLAMA_SLOW_MS = 15_000
GROUP_ORDER = ["Services", "Models", "Tools", "Machine", "Data & projects", "Integrations"]

# module state
_GEMINI_CACHE: dict[str, Any] = {}  # {"at": epoch, "check": {...}}
_PULLS: dict[str, dict[str, Any]] = {}  # model -> {"state": pulling|done|error, "at", "detail"}
_EXT: dict[str, Any] = {"last": None, "count": 0}  # extension requests seen (access-log filter)
STARTED_AT = time.time()


def reset_state() -> None:
    _GEMINI_CACHE.clear()
    _PULLS.clear()
    _EXT.update({"last": None, "count": 0})


# ------------------------------------------------------------------ helpers

def check(cid: str, name: str, group: str, status: str, detail: str, *, fix: dict | None = None,
          critical: bool | None = None, **extra: Any) -> dict[str, Any]:
    out = {
        "id": cid, "name": name, "group": group, "status": status, "ok": status == "ok", "detail": detail,
        "critical": cid in CRITICAL if critical is None else critical, "source": "core", "fix": fix,
    }
    out.update(extra)
    return out


def cmd_fix(label: str, command: str) -> dict[str, Any]:
    return {"label": label, "command": command, "action": False}


def action_fix(label: str, command: str | None = None) -> dict[str, Any]:
    return {"label": label, "command": command, "action": True}


def ago(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "never"
    s = max(0, int((now or PROBES.now()) - ts))
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def human_bytes(n: float | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _s(orch, name: str, default: Any = None) -> Any:
    s = orch.settings
    try:
        v = s.get(name.upper())
    except Exception:
        v = None
    if v in (None, ""):
        v = getattr(s, name.lower(), None)
    return default if v in (None, "") else v


def ollama_host(orch) -> str:
    h = str(_s(orch, "ollama_host", "http://127.0.0.1:11434")).strip().rstrip("/")
    if not h.startswith(("http://", "https://")):
        h = "http://" + h
    if h.count(":") == 1:
        h += ":11434"
    return h


def local_model(orch) -> str:
    a = getattr(orch, "answerer", None)
    m = getattr(getattr(a, "local", None), "model", None)
    return m or str(_s(orch, "local_model", "qwen3:4b-instruct"))


def gemini_models(orch) -> list[str]:
    a = getattr(orch, "answerer", None)
    ms = getattr(getattr(a, "gemini", None), "models", None)
    if ms:
        return list(ms)
    return [m.strip() for m in str(_s(orch, "gemini_model", "gemini-2.5-flash")).split(",") if m.strip()]


def web_url(orch) -> str:
    return str(_s(orch, "TANAYOS_WEB_URL", "http://127.0.0.1:4100")).rstrip("/")


def router_health() -> dict[str, Any]:
    try:
        from tanayos_router.answerer import provider_health
        return provider_health()
    except Exception:  # router not installed / force_fallbacks
        return {"gemini": {}, "ollama": {"status": "unknown"}, "falling_back": False, "fallback": None,
                "recent_fallbacks": []}


class Ctx:
    """Per-run memo so several checks share one Ollama /api/tags call etc."""

    def __init__(self, orch, fast: bool) -> None:
        self.orch, self.fast = orch, fast
        self._memo: dict[str, asyncio.Future] = {}

    async def once(self, key: str, fn: Callable[[], Awaitable[Any]]) -> Any:
        if key not in self._memo:
            self._memo[key] = asyncio.ensure_future(fn())
        return await self._memo[key]

    async def run(self, cmd: list[str], timeout: float = 5.0) -> tuple[int, str, str]:
        return await asyncio.to_thread(PROBES.run, cmd, timeout)

    async def ollama_tags(self) -> list[str] | None:
        async def go():
            try:
                code, body, _ = await PROBES.http("GET", ollama_host(self.orch) + "/api/tags", timeout=2.5)
            except (httpx.HTTPError, OSError):
                return None
            if code != 200 or not isinstance(body, dict):
                return None
            return [m.get("name") or m.get("model") for m in body.get("models") or []]
        return await self.once("tags", go)

    async def ollama_ps(self) -> list[dict]:
        async def go():
            try:
                code, body, _ = await PROBES.http("GET", ollama_host(self.orch) + "/api/ps", timeout=2.5)
            except (httpx.HTTPError, OSError):
                return []
            return list(body.get("models") or []) if code == 200 and isinstance(body, dict) else []
        return await self.once("ps", go)


def _has(tags: list[str], name: str) -> bool:
    return name in tags or (":" not in name and f"{name}:latest" in tags)


# ------------------------------------------------------------------ services

async def check_launchagents(ctx: Ctx) -> dict:
    uid = PROBES.uid()
    states, missing, down = [], [], []
    for label in LABELS:
        rc, out, _ = await ctx.run(["launchctl", "print", f"gui/{uid}/{label}"], 5)
        short = label.removeprefix("com.tanayos.")
        if rc != 0:
            missing.append(short)
            states.append(f"{short}: not installed")
            continue
        m = re.search(r"^\s*state = (\S+)", out, re.M)
        pid = re.search(r"^\s*pid = (\d+)", out, re.M)
        state = m.group(1) if m else "unknown"
        if state != "running":
            down.append(short)
        states.append(f"{short}: {state}" + (f" (pid {pid.group(1)})" if pid else ""))
    detail = " · ".join(states)
    if down:
        return check("launchagents", "LaunchAgents", "Services", "fail", detail + " — loaded but not running.",
                     fix=cmd_fix("Check the logs", "scripts/service.sh status && scripts/service.sh logs orchestrator"))
    if missing:
        return check("launchagents", "LaunchAgents", "Services", "warn",
                     detail + " — TanayOS won't start at login (fine if you use scripts/dev.sh).",
                     fix=cmd_fix("Install the LaunchAgents", "scripts/service.sh install"))
    return check("launchagents", "LaunchAgents", "Services", "ok", detail)


async def check_api(ctx: Ctx) -> dict:
    port = int(_s(ctx.orch, "orchestrator_port", 4200))
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        code, _, ms = await PROBES.http("GET", url, timeout=3)
    except (httpx.HTTPError, OSError) as exc:
        return check("api", "API (orchestrator)", "Services", "fail",
                     f"{url} not reachable: {type(exc).__name__}",
                     fix=cmd_fix("Restart the API", f"launchctl kickstart -k gui/{PROBES.uid()}/com.tanayos.orchestrator"))
    if code != 200:
        return check("api", "API (orchestrator)", "Services", "fail", f"{url} → HTTP {code}",
                     fix=cmd_fix("Check the logs", "scripts/service.sh logs orchestrator"))
    up = ago(STARTED_AT).replace(" ago", "")
    return check("api", "API (orchestrator)", "Services", "ok", f"Answering on :{port} in {ms} ms · up {up}")


async def check_web(ctx: Ctx) -> dict:
    url = web_url(ctx.orch) + "/"
    try:
        code, _, ms = await PROBES.http("GET", url, timeout=6)
    except (httpx.HTTPError, OSError) as exc:
        return check("web", "Web app", "Services", "fail", f"{url} not reachable: {type(exc).__name__}",
                     fix=cmd_fix("Restart the web app", f"launchctl kickstart -k gui/{PROBES.uid()}/com.tanayos.web"))
    if code >= 500:
        return check("web", "Web app", "Services", "warn", f"{url} → HTTP {code}",
                     fix=cmd_fix("Check the logs", "scripts/service.sh logs web"))
    return check("web", "Web app", "Services", "ok", f"{url} answered in {ms} ms")


async def check_components(ctx: Ctx) -> dict:
    comps = getattr(ctx.orch, "components", {}) or {}
    details = getattr(ctx.orch, "component_details", {}) or {}
    broken = [k for k, v in comps.items() if v == "fallback"]
    if not comps:
        return check("components", "Core components", "Services", "warn", "No component info.")
    if broken:
        why = "; ".join(f"{k}: {details.get(k, 'fallback')}" for k in broken)
        return check("components", "Core components", "Services", "fail",
                     f"Running on built-in fallbacks: {why[:300]}",
                     fix=cmd_fix("Reinstall the Python packages", "scripts/setup.sh"))
    return check("components", "Core components", "Services", "ok", ", ".join(f"{k} ✓" for k in comps))


async def check_extension(ctx: Ctx) -> dict:
    now = PROBES.now()
    last = _EXT.get("last")
    if last and now - last < 5 * 60:
        return check("extension", "Chrome extension", "Services", "ok",
                     f"Last request {ago(last, now)} ({_EXT.get('count', 0)} since the API started)")
    if last:
        return check("extension", "Chrome extension", "Services", "warn",
                     f"Last request {ago(last, now)} — Chrome closed, or the extension is off?",
                     fix=cmd_fix("Check it's enabled", "chrome://extensions → TanayOS → On"))
    if now - STARTED_AT < 3 * 60:
        return check("extension", "Chrome extension", "Services", "ok",
                     "Waiting for its first request (it refreshes every 60 s)")
    return check("extension", "Chrome extension", "Services", "warn",
                 "No requests from the TanayOS extension since the API started.",
                 fix=cmd_fix("Load it", "chrome://extensions → Developer mode → Load unpacked → extension/"))


# ------------------------------------------------------------------ models

def _start_ollama_cmd() -> str:
    if PROBES.exists("/Applications/Ollama.app"):
        return "open -a Ollama"
    return "brew services start ollama"


async def check_ollama_running(ctx: Ctx) -> dict:
    tags = await ctx.ollama_tags()
    host = ollama_host(ctx.orch)
    if tags is None:
        return check("ollama_running", "Ollama running", "Models", "fail", f"Not reachable at {host}.",
                     fix=action_fix("Start Ollama", _start_ollama_cmd()))
    return check("ollama_running", "Ollama running", "Models", "ok", f"{host} · {len(tags)} model(s) pulled")


def _pull_detail(model: str) -> str | None:
    p = _PULLS.get(model)
    if not p:
        return None
    if p["state"] == "pulling":
        return f"Pulling {model}… (started {ago(p['at'])})"
    if p["state"] == "error":
        return f"Last pull failed: {p.get('detail', '')[:160]}"
    return None


async def check_ollama_model(ctx: Ctx) -> dict:
    model = local_model(ctx.orch)
    tags = await ctx.ollama_tags()
    if tags is None:
        return check("ollama_model", "Local model", "Models", "warn", f"{model}: can't tell (Ollama is down).")
    if _has(tags, model):
        return check("ollama_model", "Local model", "Models", "ok", f"{model} is pulled")
    pulling = _pull_detail(model)
    return check("ollama_model", "Local model", "Models", "fail",
                 pulling or f"{model} isn't pulled — local answers and routing fall back.",
                 fix=None if pulling and "Pulling" in pulling else action_fix(f"Pull {model}", f"ollama pull {model}"))


async def check_ollama_vision(ctx: Ctx) -> dict:
    model = str(_s(ctx.orch, "local_vision_model", "") or "")
    tags = await ctx.ollama_tags()
    if not model or tags is None:
        return check("ollama_vision", "Local vision model", "Models", "ok",
                     "Not configured" if not model else "Skipped (Ollama is down)")
    if _has(tags, model):
        return check("ollama_vision", "Local vision model", "Models", "ok", f"{model} is pulled")
    pulling = _pull_detail(model)
    return check("ollama_vision", "Local vision model", "Models", "warn",
                 pulling or f"{model} isn't pulled — image questions need Gemini or go to ChatGPT.",
                 fix=None if pulling and "Pulling" in pulling else action_fix(f"Pull {model}", f"ollama pull {model}"))


async def check_ollama_speed(ctx: Ctx) -> dict:
    model = local_model(ctx.orch)
    tags = await ctx.ollama_tags()
    if tags is None or not _has(tags, model):
        return check("ollama_speed", "Local model speed", "Models", "ok", "Skipped (model not available)")
    ps = await ctx.ollama_ps()
    loaded = [m.get("name") or m.get("model") for m in ps]
    resident = f"{model} is loaded in memory" if model in loaded else f"{model} not loaded (first answer loads it, ~25 s)"
    h = router_health().get("ollama") or {}
    if ctx.fast:
        lat = h.get("latency_ms")
        if lat is None:
            return check("ollama_speed", "Local model speed", "Models", "ok", f"{resident} · no answers timed yet")
        st = "warn" if h.get("status") == "slow" or lat > OLLAMA_SLOW_MS else "ok"
        return check("ollama_speed", "Local model speed", "Models", st,
                     f"Last answer took {lat / 1000:.1f} s ({ago(_iso_ts(h.get('at')))}) · {resident}",
                     latency_ms=lat)
    keep = str(_s(ctx.orch, "OLLAMA_KEEP_ALIVE", "2h"))
    body = {"model": model, "messages": [{"role": "user", "content": "Reply with: ok"}], "stream": False,
            "think": False, "keep_alive": keep, "options": {"num_predict": 2}}
    try:
        code, data, ms = await PROBES.http("POST", ollama_host(ctx.orch) + "/api/chat", json=body, timeout=90)
    except (httpx.HTTPError, OSError) as exc:
        return check("ollama_speed", "Local model speed", "Models", "warn", f"Test request failed: {type(exc).__name__}")
    if code >= 400:
        return check("ollama_speed", "Local model speed", "Models", "warn", f"Test request → HTTP {code}")
    load_ms = int((data or {}).get("load_duration", 0) / 1e6) if isinstance(data, dict) else 0
    st = "warn" if ms > OLLAMA_SLOW_MS else "ok"
    extra = f" (incl. {load_ms / 1000:.1f} s loading the model)" if load_ms > 1000 else ""
    hint = " — slow: Low Power Mode or memory pressure?" if st == "warn" else ""
    return check("ollama_speed", "Local model speed", "Models", st,
                 f"Tiny test answer in {ms / 1000:.1f} s{extra}{hint}", latency_ms=ms)


def _iso_ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def _router_state(orch):
    st = getattr(getattr(orch, "answerer", None), "state", None)
    if st is not None and hasattr(st, "count_gemini_request"):
        return st
    try:
        from tanayos_router.state import RouterState
        return RouterState(Path(orch.settings.data_dir) / "router_state.json",
                           int(_s(orch, "gemini_daily_limit", 200)))
    except Exception:
        return None


async def gemini_live_test(orch) -> dict:
    """One tiny generateContent per model until one answers. Records per-model health in the router."""
    key = str(_s(orch, "gemini_api_key", "") or "")
    base = str(_s(orch, "gemini_base_url", "https://generativelanguage.googleapis.com")).rstrip("/")
    try:
        from tanayos_router.gemini import record_gemini, status_for_http
    except Exception:  # pragma: no cover - router missing
        record_gemini = None

        def status_for_http(code: int) -> str:
            return "ok" if code < 400 else "error"
    state = _router_state(orch)
    tried: list[dict] = []
    body = {"contents": [{"role": "user", "parts": [{"text": "Reply with: ok"}]}],
            "generationConfig": {"maxOutputTokens": 16}}
    for model in gemini_models(orch):
        url = f"{base}/v1beta/models/{model}:generateContent"
        try:
            code, data, ms = await PROBES.http("POST", url, json=body, headers={"x-goog-api-key": key}, timeout=20)
        except (httpx.HTTPError, OSError) as exc:
            st = "timeout" if isinstance(exc, httpx.TimeoutException) else "unreachable"
            tried.append({"model": model, "status": st, "latency_ms": None})
            if record_gemini:
                record_gemini(model, st, None, repr(exc))
            continue
        if state is not None:
            try:
                state.count_gemini_request()
            except Exception:
                pass
        st = status_for_http(code)
        msg = ""
        if code >= 400 and isinstance(data, dict):
            msg = str((data.get("error") or {}).get("message", ""))[:160]
        if record_gemini:
            record_gemini(model, st, ms, msg, code=code)
        tried.append({"model": model, "status": st, "code": code, "latency_ms": ms, "detail": msg})
        if code < 400:
            break
        if code not in (404, 429, 500, 502, 503, 504):
            break  # bad key / bad request: other models won't help
    return {"at": PROBES.now(), "tried": tried}


def _gemini_check_from(res: dict, cached: bool) -> dict:
    tried = res.get("tried") or []
    when = f" · tested {ago(res.get('at'))}" if cached else ""
    ok = next((t for t in tried if t["status"] == "ok"), None)
    before = [t for t in tried if t["status"] != "ok"]
    why = ", ".join(f"{t['model']} {t['status']}" + (f" ({t['code']})" if t.get("code") else "") for t in before)
    models = {t["model"]: t for t in tried}
    retest = action_fix("Re-test now")
    if ok and not before:
        return check("gemini", "Gemini API key", "Models", "ok",
                     f"Works — {ok['model']} answered in {ok['latency_ms']} ms{when}", fix=retest,
                     answered_by=ok["model"], models=models)
    if ok:
        return check("gemini", "Gemini API key", "Models", "warn",
                     f"Key works, but {why} → answered by {ok['model']}{when}", fix=retest,
                     answered_by=ok["model"], models=models)
    if any(t.get("code") in (400, 401, 403) for t in tried):
        return check("gemini", "Gemini API key", "Models", "fail",
                     f"Key rejected: {why}{when}",
                     fix=cmd_fix("Get a new key", "https://aistudio.google.com/apikey → put GEMINI_API_KEY=… in .env, restart the API"),
                     models=models)
    if tried and all(t["status"] == "quota" for t in tried):
        return check("gemini", "Gemini API key", "Models", "warn",
                     f"Free-tier quota used up ({why}) — answering locally until it resets{when}", fix=retest,
                     models=models)
    return check("gemini", "Gemini API key", "Models", "warn",
                 f"No Gemini model answered: {why or 'nothing tried'}{when} — answering locally.", fix=retest,
                 models=models)


async def check_gemini(ctx: Ctx, *, force: bool = False) -> dict:
    orch = ctx.orch
    if not _s(orch, "gemini_api_key", ""):
        return check("gemini", "Gemini API key", "Models", "warn",
                     "GEMINI_API_KEY isn't set — general questions are answered by the local model.",
                     fix=cmd_fix("Add a free key", "https://aistudio.google.com/apikey → GEMINI_API_KEY=… in .env, restart the API"))
    state = _router_state(orch)
    if state is not None and getattr(state, "gemini_exhausted", lambda: False)():
        return check("gemini", "Gemini API key", "Models", "warn",
                     "Daily Gemini quota used up — answering locally until tomorrow.")
    c = _GEMINI_CACHE.get("res")
    fresh = c is not None and PROBES.now() - c.get("at", 0) < GEMINI_TTL_S
    if fresh and not force:
        return _gemini_check_from(c, cached=True)
    if ctx.fast and not force and c is not None:
        # fast mode re-uses the last live test (older than 10 min is fine: real answers update the router's
        # per-model health, shown on the Models card); only the very first run in a process tests live
        seen = router_health().get("gemini") or {}
        newer = {m: h for m, h in seen.items() if (_iso_ts(h.get("at")) or 0) > c.get("at", 0) + 2}  # not the test itself
        if newer:
            ok = [m for m, h in newer.items() if h.get("status") == "ok"]
            bad = [f"{m} {h.get('status')}" for m, h in newer.items() if h.get("status") != "ok"]
            detail = ("Recent answers: " + ", ".join([f"{m} ok" for m in ok] + bad))
            return check("gemini", "Gemini API key", "Models", "warn" if bad else "ok", detail,
                         fix=action_fix("Re-test now"))
        return _gemini_check_from(c, cached=True)
    res = await gemini_live_test(orch)
    _GEMINI_CACHE["res"] = res
    return _gemini_check_from(res, cached=False)


async def check_fallback(ctx: Ctx) -> dict:
    h = router_health()
    fb = h.get("fallback")
    recent = h.get("recent_fallbacks") or []
    if h.get("falling_back") and fb:
        return check("model_fallback", "Answer fallbacks", "Models", "warn",
                     f"Falling back now: {fb.get('note')} ({ago(_iso_ts(fb.get('at')))})", fallback=fb)
    if recent:
        last = recent[0]
        return check("model_fallback", "Answer fallbacks", "Models", "ok",
                     f"Preferred models answering. Last fallback {ago(_iso_ts(last.get('at')))}: {last.get('note')}")
    return check("model_fallback", "Answer fallbacks", "Models", "ok", "No fallbacks since the API started")


# ------------------------------------------------------------------ tools

async def check_claude_cli(ctx: Ctx) -> dict:
    bin_ = str(_s(ctx.orch, "claude_bin", "claude"))
    path = PROBES.which(bin_) if "/" not in bin_ else (bin_ if PROBES.exists(bin_) else None)
    if not path:
        return check("claude_cli", "Claude Code CLI", "Tools", "fail", f"`{bin_}` not found on PATH — agents can't run.",
                     fix=cmd_fix("Install it", "npm install -g @anthropic-ai/claude-code"))
    rc, out, err = await ctx.run([path, "--version"], 15)
    if rc != 0:
        return check("claude_cli", "Claude Code CLI", "Tools", "fail", f"`claude --version` failed: {(err or out)[:160]}",
                     fix=cmd_fix("Reinstall", "npm install -g @anthropic-ai/claude-code"))
    version = out.strip().splitlines()[0] if out.strip() else "?"
    who = await _claude_login(ctx)
    if who is None:
        return check("claude_cli", "Claude Code CLI", "Tools", "warn", f"{version} · not logged in",
                     fix=cmd_fix("Log in", "claude   (then type /login)"))
    return check("claude_cli", "Claude Code CLI", "Tools", "ok", f"{version} · logged in{who}")


async def _claude_login(ctx: Ctx) -> str | None:
    """' as <email>' / '' when logged in, None when not. Never uses tokens (reads local state only)."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return " (ANTHROPIC_API_KEY)"
    raw = PROBES.read_text(PROBES.home() / ".claude.json")
    if raw:
        try:
            import json
            acct = (json.loads(raw) or {}).get("oauthAccount") or {}
            if acct:
                email = acct.get("emailAddress")
                return f" as {email}" if email else ""
        except ValueError:
            pass
    if PROBES.exists(PROBES.home() / ".claude/.credentials.json"):
        return ""
    rc, _, _ = await ctx.run(["security", "find-generic-password", "-s", "Claude Code-credentials"], 5)
    return "" if rc == 0 else None


async def check_docker(ctx: Ctx) -> dict:
    path = PROBES.which("docker")
    if not path:
        if PROBES.exists("/Applications/Docker.app"):
            path = "/Applications/Docker.app/Contents/Resources/bin/docker"
        else:
            return check("docker", "Docker", "Tools", "warn", "Not installed (only needed by projects that use it).",
                         fix=cmd_fix("Install", "brew install --cask docker"))
    open_fix = action_fix("Start Docker", "open -a Docker") if PROBES.exists("/Applications/Docker.app") else \
        cmd_fix("Start Docker", "open -a Docker")
    if ctx.fast:
        rc, _, _ = await ctx.run(["pgrep", "-f", "com.docker.backend|Docker Desktop|dockerd"], 3)
        if rc != 0:
            return check("docker", "Docker", "Tools", "warn", "Docker isn't running.", fix=open_fix)
        return check("docker", "Docker", "Tools", "ok", "Docker is running")
    rc, out, err = await ctx.run([path, "info", "--format", "{{.ServerVersion}}"], 10)
    if rc != 0:
        return check("docker", "Docker", "Tools", "warn",
                     "Docker isn't running" + (" (timed out)" if rc == 124 else "") + ".", fix=open_fix)
    return check("docker", "Docker", "Tools", "ok", f"Engine {out.strip()} running")


async def check_git(ctx: Ctx) -> dict:
    git = PROBES.which("git")
    if not git:
        return check("git", "git + GitHub CLI", "Tools", "fail", "git not found.", fix=cmd_fix("Install", "xcode-select --install"))
    rc, out, _ = await ctx.run([git, "--version"], 5)
    gv = out.strip().removeprefix("git version ") if rc == 0 else "?"
    gh = PROBES.which("gh")
    if not gh:
        return check("git", "git + GitHub CLI", "Tools", "warn", f"git {gv} · gh not installed (push/PR links need it).",
                     fix=cmd_fix("Install gh", "brew install gh && gh auth login"))
    rc, out, err = await ctx.run([gh, "auth", "status"], 8)
    text = out + err
    if rc != 0:
        return check("git", "git + GitHub CLI", "Tools", "warn", f"git {gv} · gh not logged in.",
                     fix=cmd_fix("Log in", "gh auth login"))
    m = re.search(r"Logged in to (\S+) account (\S+)", text) or re.search(r"Logged in to (\S+) as (\S+)", text)
    who = f" as {m.group(2)}" if m else ""
    return check("git", "git + GitHub CLI", "Tools", "ok", f"git {gv} · gh logged in{who}")


async def check_notifier(ctx: Ctx) -> dict:
    try:
        from tanayos_core import notify as core_notify
        tn = core_notify.find_terminal_notifier()
        disabled = core_notify.notifications_disabled()
    except Exception:
        tn, disabled = PROBES.which("terminal-notifier"), False
    hint = "If banners don't appear: System Settings → Notifications → terminal-notifier → Allow."
    test = action_fix("Send a test notification")
    if disabled:
        return check("notifications", "Notifications", "Tools", "warn",
                     "Disabled (TANAYOS_NOTIFY=0 or not macOS).")
    if not tn:
        return check("notifications", "Notifications", "Tools", "warn",
                     "terminal-notifier not found — using osascript (no click-to-open).",
                     fix=cmd_fix("Install", "brew install terminal-notifier"))
    return check("notifications", "Notifications", "Tools", "ok", f"terminal-notifier found. {hint}", fix=test)


# ------------------------------------------------------------------ machine

async def check_disk(ctx: Ctx) -> dict:
    free, total = PROBES.disk_free(Path(ctx.orch.settings.data_dir))
    detail = f"{human_bytes(free)} free of {human_bytes(total)}"
    fix = cmd_fix("See what's big", "du -sh ~/Library/Caches ~/.ollama/models ~/Downloads 2>/dev/null")
    if free < 2 * 1024 ** 3:
        return check("disk", "Disk space", "Machine", "fail", detail + " — builds and models will fail.", fix=fix)
    if free < 10 * 1024 ** 3:
        return check("disk", "Disk space", "Machine", "warn", detail, fix=fix)
    return check("disk", "Disk space", "Machine", "ok", detail)


async def check_low_power(ctx: Ctx) -> dict:
    rc, out, _ = await ctx.run(["pmset", "-g"], 4)
    if rc != 0:
        return check("low_power", "Low Power Mode", "Machine", "ok", "Unknown (pmset unavailable)")
    m = re.search(r"lowpowermode\s+(\d)", out)
    if m and m.group(1) == "1":
        return check("low_power", "Low Power Mode", "Machine", "warn",
                     "On — local Qwen answers are ~3× slower.",
                     fix=cmd_fix("Turn it off on the charger",
                                 "System Settings → Battery → Low Power Mode → Only on Battery"))
    return check("low_power", "Low Power Mode", "Machine", "ok", "Off")


async def check_memory(ctx: Ctx) -> dict:
    rc, out, _ = await ctx.run(["memory_pressure"], 6)
    m = re.search(r"free percentage:\s*(\d+)%", out) if rc == 0 else None
    free_pct = int(m.group(1)) if m else None
    rc2, out2, _ = await ctx.run(["sysctl", "vm.swapusage"], 4)
    s = re.search(r"used = ([\d.]+)([MG])", out2) if rc2 == 0 else None
    swap_mb = (float(s.group(1)) * (1024 if s.group(2) == "G" else 1)) if s else None
    ps = await ctx.ollama_ps()
    resident = ", ".join(f"{m_.get('name')} ({human_bytes(m_.get('size'))})" for m_ in ps if m_.get("name"))
    parts = []
    if free_pct is not None:
        parts.append(f"{free_pct}% memory free")
    if swap_mb is not None:
        parts.append(f"swap {swap_mb / 1024:.1f} GB used")
    if resident:
        parts.append(f"Ollama holds {resident}")
    detail = " · ".join(parts) or "Unknown"
    fix = cmd_fix("Free memory", "Quit unused apps/browser tabs; `ollama stop <model>` unloads a model")
    if free_pct is not None and free_pct < 5:
        return check("memory", "Memory pressure", "Machine", "fail", detail, fix=fix)
    if (free_pct is not None and free_pct < 15) or (swap_mb is not None and swap_mb > 4096):
        return check("memory", "Memory pressure", "Machine", "warn", detail + " — expect slow local answers.", fix=fix)
    return check("memory", "Memory pressure", "Machine", "ok", detail)


# ------------------------------------------------------------------ data & projects

def backup_dir(orch) -> Path:
    return Path(orch.settings.data_dir) / "backups"


def _backups(orch) -> list[tuple[str, float, int]]:
    data = Path(orch.settings.data_dir)
    found = PROBES.glob(data, "tanayos.db.bak*") + PROBES.glob(backup_dir(orch), "*.db*")
    return sorted(found, key=lambda t: t[1], reverse=True)


async def check_db(ctx: Ctx) -> dict:
    db = Path(ctx.orch.settings.db_path)
    size = PROBES.file_size(db)
    if size is None:
        return check("db", "Database & backups", "Data & projects", "fail", f"{db} is missing.")
    wal = PROBES.file_size(Path(str(db) + "-wal")) or 0
    backups = _backups(ctx.orch)
    sz = human_bytes(size) + (f" (+{human_bytes(wal)} WAL)" if wal > 1024 * 1024 else "")
    fix = action_fix("Back up now", f"sqlite3 {db} \".backup '{backup_dir(ctx.orch)}/tanayos-<date>.db'\"")
    if not backups:
        return check("db", "Database & backups", "Data & projects", "warn", f"DB {sz} · no backups yet.", fix=fix)
    newest = backups[0][1]
    detail = f"DB {sz} · {len(backups)} backup(s), newest {ago(newest)}"
    if PROBES.now() - newest > 7 * 86400:
        return check("db", "Database & backups", "Data & projects", "warn", detail + " — over a week old.", fix=fix)
    if size > 1024 ** 3:
        return check("db", "Database & backups", "Data & projects", "warn", detail + " — DB over 1 GB.", fix=fix)
    return check("db", "Database & backups", "Data & projects", "ok", detail, fix=fix)


async def check_projects(ctx: Ctx) -> dict:
    cfgs = ctx.orch.project_configs()
    missing = [c.name for c in cfgs if not PROBES.is_dir(c.path)]
    errors = getattr(ctx.orch, "project_load_errors", {}) or {}
    if missing or errors:
        bits = []
        if missing:
            bits.append("missing folder: " + ", ".join(missing))
        if errors:
            bits.append("bad config: " + ", ".join(f"{k} ({str(v)[:60]})" for k, v in errors.items()))
        return check("projects", "Project folders", "Data & projects", "warn", "; ".join(bits),
                     fix=cmd_fix("Fix the path", "Edit projects/<id>.yaml → path:"))
    return check("projects", "Project folders", "Data & projects", "ok", f"All {len(cfgs)} project folders exist")


async def check_devservers(ctx: Ctx) -> list[dict]:
    orch = ctx.orch
    ds = getattr(orch, "devservers", None)
    if ds is None:
        return []
    out = []
    for cfg in orch.project_configs():
        try:
            if ds.port_of(cfg) is None:
                continue
            st = await asyncio.to_thread(ds.status, cfg)
        except Exception as exc:
            out.append(check(f"devserver.{cfg.id}", f"Dev server · {cfg.name}", "Data & projects", "warn",
                             f"Status failed: {exc!r}"[:200]))
            continue
        state = st.get("state") or ("running" if st.get("running") else "stopped")
        url = st.get("url") or ""
        restart = action_fix("Restart it")
        if state == "crashed" or st.get("crashed"):
            out.append(check(f"devserver.{cfg.id}", f"Dev server · {cfg.name}", "Data & projects", "warn",
                             f"Crashed{(' · ' + url) if url else ''} — see its log on the project page.", fix=restart))
        elif state in ("running", "starting"):
            who = "" if st.get("managed", True) else " (started outside TanayOS)"
            out.append(check(f"devserver.{cfg.id}", f"Dev server · {cfg.name}", "Data & projects", "ok",
                             f"{state.capitalize()} at {url}{who}"))
        else:
            out.append(check(f"devserver.{cfg.id}", f"Dev server · {cfg.name}", "Data & projects", "ok",
                             "Stopped (starts on demand)"))
    return out


async def check_claude_sessions(ctx: Ctx) -> dict:
    orch = ctx.orch
    procs = await asyncio.to_thread(PROBES.claude_processes)
    ours: set[int] = set()
    try:
        if orch.agents_available:
            ours = {a.process_id for a in orch.agent_manager.list() if getattr(a, "process_id", None)}
    except Exception:
        pass
    ext = [p for p in procs if p.pid not in ours]
    if not ext:
        return check("claude_sessions", "External Claude sessions", "Data & projects", "ok", "None open")
    in_projects = []
    for cfg in orch.project_configs():
        root = str(Path(cfg.path).expanduser())
        hits = [p for p in ext if p.cwd and (p.cwd == root or p.cwd.startswith(root + "/"))]
        if hits:
            in_projects.append(f"{cfg.name} (pid {', '.join(str(p.pid) for p in hits)})")
    if in_projects:
        return check("claude_sessions", "External Claude sessions", "Data & projects", "warn",
                     f"Open in {', '.join(in_projects)} — TanayOS won't start a run there until it's closed.",
                     fix=cmd_fix("Close it", "Exit that Claude session (/exit) in VS Code or the terminal"))
    return check("claude_sessions", "External Claude sessions", "Data & projects", "ok",
                 f"{len(ext)} open, none inside a TanayOS project")


# ------------------------------------------------------------------ registry

CheckFn = Callable[[Ctx], Awaitable[Any]]
CORE_CHECKS: list[CheckFn] = [
    check_api, check_web, check_launchagents, check_components, check_extension,
    check_ollama_running, check_ollama_model, check_ollama_vision, check_ollama_speed, check_gemini, check_fallback,
    check_claude_cli, check_docker, check_git, check_notifier,
    check_disk, check_memory, check_low_power,
    check_db, check_projects, check_devservers, check_claude_sessions,
]


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:48] or "check"


def normalize_integration(r: dict) -> dict:
    """{"name", "ok", "detail", "fix"?, "status"?} from an integration's doctor() → the core check shape."""
    src = str(r.get("source") or "integration")
    name = str(r.get("name") or "check")
    status = r.get("status") if r.get("status") in ("ok", "warn", "fail") else ("ok" if r.get("ok") else "fail")
    fix = r.get("fix")
    if isinstance(fix, str) and fix:
        fix = cmd_fix("How to fix", fix)
    elif isinstance(fix, dict):
        fix = {"label": fix.get("label") or "How to fix", "command": fix.get("command"), "action": False}
    else:
        fix = None
    return check(str(r.get("id") or f"{src}.{_slug(name)}"), name, "Integrations", status,
                 str(r.get("detail") or ""), fix=fix, critical=False, source=src)


async def _guard(fn: CheckFn, ctx: Ctx, timeout: float) -> list[dict]:
    name = fn.__name__.removeprefix("check_")
    try:
        res = await asyncio.wait_for(fn(ctx), timeout)
    except asyncio.TimeoutError:
        return [check(name, name.replace("_", " ").capitalize(), "Services", "warn", f"Check timed out after {timeout:g}s")]
    except Exception as exc:
        log.exception("doctor check %s crashed", name)
        return [check(name, name.replace("_", " ").capitalize(), "Services", "warn", f"Check crashed: {exc!r}"[:240])]
    return res if isinstance(res, list) else [res]


async def run_core(orch, *, fast: bool) -> list[dict]:
    ctx = Ctx(orch, fast)
    timeout = 15.0 if fast else 100.0
    results = await asyncio.gather(*(_guard(fn, ctx, timeout) for fn in CORE_CHECKS))
    return [c for group in results for c in group]


async def run_integrations(orch, timeout: float = 20.0) -> list[dict]:
    from . import doctor_checks
    try:
        raw = await asyncio.wait_for(doctor_checks(orch), timeout)
    except asyncio.TimeoutError:
        return [check("integrations", "Integration self-checks", "Integrations", "warn",
                      f"Timed out after {timeout:g}s", critical=False)]
    except Exception as exc:
        return [check("integrations", "Integration self-checks", "Integrations", "warn", repr(exc)[:200], critical=False)]
    return [normalize_integration(r) for r in raw if isinstance(r, dict)]


def summarize(checks: list[dict]) -> dict[str, int]:
    out = {"ok": 0, "warn": 0, "fail": 0}
    for c in checks:
        out[c["status"]] = out.get(c["status"], 0) + 1
    return out


def sort_checks(checks: list[dict]) -> list[dict]:
    rank = {"fail": 0, "warn": 1, "ok": 2}
    gi = {g: i for i, g in enumerate(GROUP_ORDER)}
    return sorted(checks, key=lambda c: (gi.get(c["group"], 99), rank.get(c["status"], 3)))


# ------------------------------------------------------------------ fixes (non-destructive only)

async def _wait_ollama(orch, seconds: float = 15.0) -> bool:
    end = PROBES.now() + seconds
    while True:
        try:
            code, _, _ = await PROBES.http("GET", ollama_host(orch) + "/api/tags", timeout=2)
            if code == 200:
                return True
        except (httpx.HTTPError, OSError):
            pass
        if PROBES.now() >= end:
            return False
        await asyncio.sleep(1.0)


async def fix_start_ollama(orch, _cid: str) -> dict:
    if PROBES.exists("/Applications/Ollama.app"):
        started, how = PROBES.spawn(["open", "-a", "Ollama"]), "open -a Ollama"
    else:
        brew = PROBES.which("brew")
        if not brew:
            return {"ok": False, "message": "Ollama isn't installed. Get it from https://ollama.com/download"}
        rc, _, err = await asyncio.to_thread(PROBES.run, [brew, "services", "start", "ollama"], 30)
        started, how = rc == 0, "brew services start ollama"
        if not started:
            return {"ok": False, "message": f"`{how}` failed: {err[:200]}"}
    if not started:
        return {"ok": False, "message": f"Couldn't run `{how}`."}
    up = await _wait_ollama(orch)
    return {"ok": up, "message": f"Ran `{how}` — Ollama is up." if up else f"Ran `{how}`; Ollama isn't answering yet."}


async def _pull(orch, model: str) -> None:
    _PULLS[model] = {"state": "pulling", "at": PROBES.now()}
    try:
        code, body, _ = await PROBES.http("POST", ollama_host(orch) + "/api/pull",
                                          json={"model": model, "stream": False}, timeout=3600)
        if code >= 400:
            raise RuntimeError(f"HTTP {code}: {str(body)[:160]}")
        _PULLS[model] = {"state": "done", "at": PROBES.now()}
    except Exception as exc:
        _PULLS[model] = {"state": "error", "at": PROBES.now(), "detail": repr(exc)}


_PULL_TASKS: set[asyncio.Task] = set()


async def fix_pull_model(orch, cid: str) -> dict:
    model = local_model(orch) if cid == "ollama_model" else str(_s(orch, "local_vision_model", ""))
    if not model:
        return {"ok": False, "message": "No model configured."}
    if (await Ctx(orch, True).ollama_tags()) is None:
        return {"ok": False, "message": "Start Ollama first."}
    if (_PULLS.get(model) or {}).get("state") == "pulling":
        return {"ok": True, "message": f"Already pulling {model}."}
    t = asyncio.create_task(_pull(orch, model))
    _PULL_TASKS.add(t)
    t.add_done_callback(_PULL_TASKS.discard)
    return {"ok": True, "message": f"Pulling {model} in the background (several GB; this can take a while)."}


async def fix_open_docker(orch, _cid: str) -> dict:
    if not PROBES.exists("/Applications/Docker.app"):
        return {"ok": False, "message": "Docker Desktop isn't installed."}
    ok = PROBES.spawn(["open", "-a", "Docker"])
    return {"ok": ok, "message": "Starting Docker Desktop (takes ~30 s)." if ok else "Couldn't open Docker."}


async def fix_test_notification(orch, _cid: str) -> dict:
    res = orch.notifier.send_test()
    if res.get("sent"):
        return {"ok": True, "message": f"Sent via {res.get('method')}. Didn't see it? Allow notifications for "
                                       "terminal-notifier in System Settings → Notifications."}
    return {"ok": False, "message": "The notification couldn't be sent (notifications disabled?)."}


def _backup_now(db: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"tanayos-{datetime.now().strftime('%Y%m%d-%H%M%S')}.db"
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()
    return dest


async def fix_backup_db(orch, _cid: str) -> dict:
    db = Path(orch.settings.db_path)
    if not db.exists():
        return {"ok": False, "message": f"{db} doesn't exist."}
    dest = await asyncio.to_thread(_backup_now, db, backup_dir(orch))
    return {"ok": True, "message": f"Backed up to {dest.name} ({human_bytes(dest.stat().st_size)})."}


async def fix_retest_gemini(orch, _cid: str) -> dict:
    _GEMINI_CACHE.clear()
    c = await check_gemini(Ctx(orch, False), force=True)
    return {"ok": c["status"] != "fail", "message": c["detail"], "check": c}


async def fix_restart_devserver(orch, cid: str) -> dict:
    pid = cid.split(".", 1)[1]
    cfg = orch.project_config(pid)
    if cfg is None:
        return {"ok": False, "message": f"Unknown project {pid}."}
    ds = orch.devservers
    st = await asyncio.to_thread(ds.status, cfg)
    if st.get("running") and not st.get("managed", True):
        return {"ok": False, "message": "It was started outside TanayOS, so it's left alone."}
    await ds.restart(cfg)
    return {"ok": True, "message": f"Restarting {cfg.name}'s dev server."}


FixFn = Callable[[Any, str], Awaitable[dict]]


def fix_for(cid: str) -> FixFn | None:
    if cid.startswith("devserver."):
        return fix_restart_devserver
    return {
        "ollama_running": fix_start_ollama,
        "ollama_model": fix_pull_model,
        "ollama_vision": fix_pull_model,
        "docker": fix_open_docker,
        "notifications": fix_test_notification,
        "db": fix_backup_db,
        "gemini": fix_retest_gemini,
    }.get(cid)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
