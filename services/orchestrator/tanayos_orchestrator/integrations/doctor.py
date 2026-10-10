"""doctor integration — "is everything TanayOS needs working?" (see integrations/__init__.py for the plug-in contract).

  GET  /api/integrations/doctor/checks?fast=1   run the checks (core + every integration's doctor()); fast skips the
                                                live Gemini request (cached 10 min), the Ollama speed test and
                                                `docker info`.
                                                -> {ran_at, fast, duration_ms, summary:{ok,warn,fail}, checks:[...],
                                                    models:{falling_back, fallback}}
  GET  /api/integrations/doctor/status          last run's summary + failing checks + live fallback state (cheap;
                                                runs fast checks once if nothing ran yet). Used by the top-bar dot.
  GET  /api/integrations/doctor/models          per-provider health from the model router (Gemini per model:
                                                ok/overloaded/quota/retired + latency; Ollama up/slow/down) +
                                                recent model.fallback events.
  POST /api/integrations/doctor/fix/{check_id}  run that check's safe one-click fix -> {ok, message, check?}

start(): publishes model.fallback events from the answerer on the bus (plus any buffered before start), tracks the
Chrome extension's requests, and runs fast checks every 5 min — a macOS notification only when a critical check
(API, Ollama, Claude CLI) newly FAILS (deduped across restarts in data/doctor_state.json).

Check shape: doctor_core.check(). The core checks live in doctor_core.py; system probes in doctor_probes.py."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from . import doctor_core as core

log = logging.getLogger("tanayos.doctor")

router = APIRouter(prefix="/api/integrations/doctor", tags=["doctor"])

INTERVAL_S = 300
INITIAL_DELAY_S = 45
_LAST: dict[str, Any] = {}
_LOCKS: dict[int, asyncio.Lock] = {}


def _lock() -> asyncio.Lock:
    """One lock per event loop (tests run several apps/loops in one process)."""
    loop = asyncio.get_running_loop()
    lk = _LOCKS.get(id(loop))
    if lk is None:
        _LOCKS.clear()
        lk = _LOCKS[id(loop)] = asyncio.Lock()
    return lk


# ------------------------------------------------------------------ running checks

async def run_checks(orch, *, fast: bool = True) -> dict[str, Any]:
    async with _lock():
        t0 = time.perf_counter()
        core_checks, integ = await asyncio.gather(core.run_core(orch, fast=fast), core.run_integrations(orch))
        checks = core.sort_checks(core_checks + integ)
        h = core.router_health()
        res = {
            "ran_at": core.now_iso(),
            "fast": fast,
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "summary": core.summarize(checks),
            "checks": checks,
            "groups": core.GROUP_ORDER,
            "models": {"falling_back": bool(h.get("falling_back")), "fallback": h.get("fallback")},
        }
        _LAST.clear()
        _LAST.update(res)
        return res


def status_view(res: dict[str, Any]) -> dict[str, Any]:
    h = core.router_health()
    bad = [c for c in res.get("checks", []) if c["status"] != "ok"]
    level = "fail" if any(c["status"] == "fail" for c in bad) else ("warn" if bad or h.get("falling_back") else "ok")
    return {
        "ran_at": res.get("ran_at"),
        "summary": res.get("summary", {}),
        "level": level,
        "problems": [{"id": c["id"], "name": c["name"], "status": c["status"], "detail": c["detail"]} for c in bad],
        "falling_back": bool(h.get("falling_back")),
        "fallback": h.get("fallback"),
    }


@router.get("/checks")
async def get_checks(request: Request, fast: int = Query(0, ge=0, le=1)) -> dict[str, Any]:
    return await run_checks(request.app.state.orch, fast=bool(fast))


@router.get("/status")
async def get_status(request: Request) -> dict[str, Any]:
    res = dict(_LAST) if _LAST else await run_checks(request.app.state.orch, fast=True)
    return status_view(res)


@router.get("/models")
async def get_models(request: Request) -> dict[str, Any]:
    orch = request.app.state.orch
    h = core.router_health()
    h["configured"] = {"gemini": core.gemini_models(orch), "local": core.local_model(orch),
                       "gemini_key": bool(core._s(orch, "gemini_api_key", ""))}
    return h


@router.post("/fix/{check_id}")
async def post_fix(check_id: str, request: Request) -> dict[str, Any]:
    fn = core.fix_for(check_id)
    if fn is None:
        raise HTTPException(404, f"no one-click fix for {check_id!r} — run the command shown instead")
    orch = request.app.state.orch
    try:
        res = await fn(orch, check_id)
    except Exception as exc:
        log.exception("doctor fix %s failed", check_id)
        return {"ok": False, "message": f"Fix failed: {exc!r}"[:300]}
    return res


# ------------------------------------------------------------------ fallback events -> bus

def _event(data: dict[str, Any]):
    from tanayos_core.models import Event
    try:
        return Event(type="model.fallback", data=data)  # once EventType lists it
    except Exception:
        # EventType doesn't list "model.fallback" yet: use model.response (persisted + valid on read-back) with a
        # marker so clients can tell; the web handles both.
        return Event(type="model.response", data={**data, "event": "model.fallback"})


async def publish_fallback(orch, e: dict[str, Any]) -> None:
    data = {k: v for k, v in e.items() if k not in ("published", "ts")}
    await orch.bus.publish(_event(data))


def _hook_fallbacks(orch):
    try:
        from tanayos_router import answerer as ans
    except Exception:
        return None

    async def listener(e: dict[str, Any]) -> None:
        await publish_fallback(orch, e)

    remove = ans.add_fallback_listener(listener)
    return remove, ans


# ------------------------------------------------------------------ extension tracking (uvicorn access log)

class _ExtensionSeen(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            args = record.args if isinstance(record.args, tuple) else ()
            path = args[2] if len(args) >= 3 else record.getMessage()
            if isinstance(path, str) and "/api/review/" in path:
                core._EXT["last"] = time.time()
                core._EXT["count"] = int(core._EXT.get("count") or 0) + 1
        except Exception:
            pass
        return True


def note_extension_request() -> None:
    core._EXT["last"] = time.time()
    core._EXT["count"] = int(core._EXT.get("count") or 0) + 1


def _install_extension_tracker() -> logging.Filter:
    f = _ExtensionSeen()
    logging.getLogger("uvicorn.access").addFilter(f)
    return f


# ------------------------------------------------------------------ critical-failure notifications

def _state_path(orch) -> Path:
    return Path(orch.settings.data_dir) / "doctor_state.json"


def _load_notified(orch) -> set[str]:
    try:
        return set(json.loads(_state_path(orch).read_text()).get("notified_failing") or [])
    except (OSError, ValueError, AttributeError):
        return set()


def _save_notified(orch, ids: set[str]) -> None:
    try:
        p = _state_path(orch)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"notified_failing": sorted(ids)}, indent=1))
        os.replace(tmp, p)
    except OSError as exc:
        log.warning("could not save doctor_state.json: %r", exc)


def notify_critical(orch, res: dict[str, Any]) -> list[str]:
    """Notify once per newly failing critical check; forget it when it recovers. Returns ids notified."""
    notified = _load_notified(orch)
    failing = {c["id"]: c for c in res.get("checks", []) if c.get("critical") and c["status"] == "fail"}
    sent: list[str] = []
    enabled = True
    try:
        enabled = bool(orch.notifier.settings.get().get("enabled", True))
    except Exception:
        pass
    for cid, c in failing.items():
        if cid in notified:
            continue
        notified.add(cid)  # dedupe even when notifications are off: no burst when they're turned back on
        if not enabled:
            continue
        try:
            n = orch.notifier
            n.sender(f"TanayOS · {c['name']} is down", c["detail"][:200],
                     open_url=f"{n.web_url}/doctor", group="tanayos-doctor")
            sent.append(cid)
        except Exception as exc:
            log.warning("doctor notification failed: %r", exc)
    notified &= set(failing)  # recovered checks can notify again next time they fail
    _save_notified(orch, notified)
    return sent


# ------------------------------------------------------------------ background loop

async def start(orch) -> None:
    hook = _hook_fallbacks(orch)
    ext_filter = _install_extension_tracker()
    try:
        if hook:
            for e in hook[1].unpublished_fallbacks():  # anything that happened before we subscribed
                await publish_fallback(orch, e)
        await asyncio.sleep(INITIAL_DELAY_S)
        while True:
            try:
                res = await run_checks(orch, fast=True)
                notify_critical(orch, res)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("doctor periodic run failed")
            await asyncio.sleep(INTERVAL_S)
    finally:
        if hook:
            hook[0]()
        logging.getLogger("uvicorn.access").removeFilter(ext_filter)
