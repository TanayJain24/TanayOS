"""Gemini API (generateContent v1beta) over plain httpx. Free-tier aware: daily request counter
+ HTTP 429 marks the quota exhausted until the local date changes."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment

from .settings import Settings
from .state import RouterState


# ---------- per-model health (in memory; read by the doctor via tanayos_router.answerer.provider_health) ----------
# status: ok | overloaded (500/502/503/504) | quota (429) | retired (404) | error (400/403/…) | unreachable | timeout
_HEALTH: dict[str, dict[str, Any]] = {}


def status_for_http(code: int) -> str:
    if code < 400:
        return "ok"
    if code == 429:
        return "quota"
    if code == 404:
        return "retired"
    if code in (500, 502, 503, 504):
        return "overloaded"
    return "error"


def record_gemini(model: str, status: str, latency_ms: int | None = None, detail: str = "", code: int | None = None) -> None:
    prev = _HEALTH.get(model) or {}
    _HEALTH[model] = {
        "model": model, "status": status, "latency_ms": latency_ms, "detail": detail[:200], "http_status": code,
        "at": datetime.now(timezone.utc).isoformat(),
        "last_ok_at": datetime.now(timezone.utc).isoformat() if status == "ok" else prev.get("last_ok_at"),
    }


def gemini_health() -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in _HEALTH.items()}


def reset_gemini_health() -> None:
    _HEALTH.clear()


class GeminiError(RuntimeError):
    def __init__(self, msg: str = "", failures: list[dict] | None = None) -> None:
        super().__init__(msg)
        self.failures: list[dict] = list(failures or [])  # [{"model", "status", "code"?, "detail"}]


class GeminiUnavailable(GeminiError):
    """No key, daily limit reached, or quota exhausted (429)."""


@dataclass
class GeminiResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    skipped: list[dict] = field(default_factory=list)  # models tried before the one that answered


class GeminiClient:
    def __init__(
        self,
        settings: Settings,
        state: RouterState,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.state = state
        # GEMINI_MODEL may be a comma-separated list, tried in order: free-tier models are often
        # overloaded (503) or retired for new keys (404), so one model name isn't reliable.
        self.models = [m.strip() for m in settings.gemini_model.split(",") if m.strip()]
        self.model = self.models[0] if self.models else ""
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.settings.gemini_api_key)

    def available(self) -> bool:
        return self.configured and not self.state.gemini_exhausted()

    def unavailable_reason(self) -> str:
        if not self.configured:
            return "GEMINI_API_KEY not set"
        if self.state.gemini_exhausted():
            return "Gemini daily quota used up"
        return ""

    async def generate(
        self,
        prompt: str,
        system: str | None = None,
        *,
        images: list[ChatAttachment] | None = None,
        max_output_tokens: int | None = None,
    ) -> GeminiResult:
        if not self.available():
            status = "unconfigured" if not self.configured else "quota"
            raise GeminiUnavailable(self.unavailable_reason(), [{"model": self.models[0] if self.models else "gemini",
                                                                 "status": status, "detail": self.unavailable_reason()}])
        parts: list[dict[str, Any]] = [{"text": prompt}]
        for img in images or []:
            parts.append({"inline_data": {"mime_type": img.mime, "data": img.data_b64}})
        body: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if max_output_tokens:
            body["generationConfig"] = {"maxOutputTokens": max_output_tokens}

        r, model, errors, rate_limited = None, "", [], 0
        failures: list[dict] = []
        t0 = time.perf_counter()
        for model in self.models:
            url = f"{self.settings.gemini_base_url.rstrip('/')}/v1beta/models/{model}:generateContent"
            t_model = time.perf_counter()
            try:
                async with httpx.AsyncClient(
                    transport=self._transport,
                    timeout=httpx.Timeout(self.settings.gemini_model_timeout_s, connect=5.0),
                ) as c:
                    resp = await c.post(url, json=body, headers={"x-goog-api-key": self.settings.gemini_api_key})
            except httpx.HTTPError as exc:
                errors.append(f"{model}: {exc!r}")
                st = "timeout" if isinstance(exc, httpx.TimeoutException) else "unreachable"
                ms = int((time.perf_counter() - t_model) * 1000)
                record_gemini(model, st, ms, repr(exc))
                failures.append({"model": model, "status": st, "detail": repr(exc)[:160]})
                continue
            ms = int((time.perf_counter() - t_model) * 1000)
            self.state.count_gemini_request()  # it reached Google, so it counts against the free tier
            if resp.status_code < 400:
                r = resp
                record_gemini(model, "ok", ms, code=resp.status_code)
                break
            if resp.status_code == 429:
                rate_limited += 1
            msg = _err_msg(resp)
            st = status_for_http(resp.status_code)
            record_gemini(model, st, ms, msg, code=resp.status_code)
            failures.append({"model": model, "status": st, "code": resp.status_code, "detail": msg[:160]})
            errors.append(f"{model}: HTTP {resp.status_code} {msg[:120]}")
            if resp.status_code not in (404, 429, 500, 502, 503, 504):
                break  # a real request error (400/403): other models won't fix it
        latency = int((time.perf_counter() - t0) * 1000)
        if r is None:
            if self.models and rate_limited == len(self.models):
                self.state.mark_gemini_exhausted()
                raise GeminiUnavailable("Gemini quota exhausted (HTTP 429 on every model)", failures)
            raise GeminiError("Gemini failed: " + "; ".join(errors), failures)
        self.model = model
        try:
            data = r.json()
        except ValueError as exc:
            raise GeminiError("Gemini returned non-JSON") from exc

        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise GeminiError(f"Gemini returned no answer ({reason})", failures + [{"model": model, "status": "blocked", "detail": str(reason)}])
        parts_out = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(p.get("text", "") for p in parts_out if not p.get("thought")).strip()
        if not text:
            raise GeminiError(f"Gemini returned empty text (finishReason={cands[0].get('finishReason')})",
                              failures + [{"model": model, "status": "empty", "detail": "empty text"}])
        um = data.get("usageMetadata") or {}
        return GeminiResult(
            text=text,
            model=self.model,
            input_tokens=int(um.get("promptTokenCount") or 0),
            output_tokens=int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0),
            latency_ms=latency,
            skipped=failures,
        )


def _err_msg(r: httpx.Response) -> str:
    try:
        return str((r.json().get("error") or {}).get("message", ""))[:300]
    except ValueError:
        return r.text[:300]
