"""Gemini API (generateContent v1beta) over plain httpx. Free-tier aware: daily request counter
+ HTTP 429 marks the quota exhausted until the local date changes."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment

from .key_manager import KeyManager, collect_keys
from .settings import Settings
from .state import RouterState

GEMINI_KEEPALIVE_S = 600.0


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
        models: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.state = state
        # GEMINI_MODEL may be a comma-separated list, tried in order: free-tier models are often
        # overloaded (503) or retired for new keys (404), so one model name isn't reliable.
        self.models = [m.strip() for m in (models or settings.gemini_model).split(",") if m.strip()]
        self.model = self.models[0] if self.models else "gemini-2.5-flash"
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        keys = list(getattr(settings, "gemini_api_keys", None) or [])
        if not keys:
            keys = collect_keys("GEMINI_API_KEY", getattr(settings, "env", None))
        if not keys and settings.gemini_api_key:
            keys = [settings.gemini_api_key]
        self._keys = KeyManager("GEMINI_API_KEY", keys=keys)

    @property
    def configured(self) -> bool:
        return bool(self._keys.current() or self.settings.gemini_api_key)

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
        thinking_level: str | None = None,
        response_mime_type: str | None = None,
        response_schema: dict[str, Any] | None = None,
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
        gen_cfg: dict[str, Any] = {}
        if max_output_tokens:
            gen_cfg["maxOutputTokens"] = max_output_tokens
        if thinking_level:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level}
        if response_mime_type:
            gen_cfg["responseMimeType"] = response_mime_type
        if response_schema:
            gen_cfg["responseSchema"] = response_schema
        if gen_cfg:
            body["generationConfig"] = gen_cfg

        r, model, errors, rate_limited = None, "", [], 0
        failures: list[dict] = []
        t0 = time.perf_counter()
        key_slots = self._keys.keys or [self.settings.gemini_api_key]
        for _key_try in range(max(len(key_slots), 1)):
            api_key = self._keys.current() or self.settings.gemini_api_key
            key_429 = 0
            for model in self.models:
                url = f"{self.settings.gemini_base_url.rstrip('/')}/v1beta/models/{model}:generateContent"
                t_model = time.perf_counter()
                try:
                    if self._transport is None:
                        if self._client is None:
                            self._client = httpx.AsyncClient(
                                timeout=httpx.Timeout(self.settings.gemini_model_timeout_s, connect=5.0),
                                limits=httpx.Limits(
                                    max_connections=10,
                                    max_keepalive_connections=5,
                                    keepalive_expiry=GEMINI_KEEPALIVE_S,
                                ),
                            )
                        resp = await self._client.post(url, json=body, headers={"x-goog-api-key": api_key})
                    else:
                        async with httpx.AsyncClient(
                            transport=self._transport,
                            timeout=httpx.Timeout(self.settings.gemini_model_timeout_s, connect=5.0),
                        ) as c:
                            resp = await c.post(url, json=body, headers={"x-goog-api-key": api_key})
                except httpx.TimeoutException as exc:
                    errors.append(f"{model}: {exc!r}")
                    ms = int((time.perf_counter() - t_model) * 1000)
                    record_gemini(model, "timeout", ms, repr(exc))
                    failures.append({"model": model, "status": "timeout", "detail": repr(exc)[:160]})
                    continue
                except httpx.HTTPError as exc:
                    errors.append(f"{model}: {exc!r}")
                    st = "unreachable"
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
                    key_429 += 1
                msg = _err_msg(resp)
                st = status_for_http(resp.status_code)
                record_gemini(model, st, ms, msg, code=resp.status_code)
                failures.append({"model": model, "status": st, "code": resp.status_code, "detail": msg[:160]})
                errors.append(f"{model}: HTTP {resp.status_code} {msg[:120]}")
                if resp.status_code not in (404, 429, 500, 502, 503, 504):
                    break  # a real request error (400/403): other models won't fix it
            if r is not None:
                break
            if key_429 and self._keys.rotate(exhausted=True):
                continue
            break
        latency = int((time.perf_counter() - t0) * 1000)
        if r is None:
            if self.models and rate_limited >= len(self.models) and not self._keys.configured():
                self.state.mark_gemini_exhausted()
                raise GeminiUnavailable("Gemini quota exhausted (HTTP 429 on every model)", failures)
            if self.models and rate_limited > 0 and all(f.get("code") == 429 for f in failures if f.get("code")):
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

    async def aclose(self) -> None:
        """Close the persistent production connection pool."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None


def _err_msg(r: httpx.Response) -> str:
    try:
        return str((r.json().get("error") or {}).get("message", ""))[:300]
    except ValueError:
        return r.text[:300]
