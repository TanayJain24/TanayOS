"""Gemini API (generateContent v1beta) over plain httpx. Free-tier aware: daily request counter
+ HTTP 429 marks the quota exhausted until the local date changes."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment

from .settings import Settings
from .state import RouterState


class GeminiError(RuntimeError):
    pass


class GeminiUnavailable(GeminiError):
    """No key, daily limit reached, or quota exhausted (429)."""


@dataclass
class GeminiResult:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0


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
        self.model = settings.gemini_model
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
            raise GeminiUnavailable(self.unavailable_reason())
        parts: list[dict[str, Any]] = [{"text": prompt}]
        for img in images or []:
            parts.append({"inline_data": {"mime_type": img.mime, "data": img.data_b64}})
        body: dict[str, Any] = {"contents": [{"role": "user", "parts": parts}]}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if max_output_tokens:
            body["generationConfig"] = {"maxOutputTokens": max_output_tokens}

        url = f"{self.settings.gemini_base_url.rstrip('/')}/v1beta/models/{self.model}:generateContent"
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=httpx.Timeout(self.settings.answer_timeout_s, connect=5.0)
            ) as c:
                r = await c.post(url, json=body, headers={"x-goog-api-key": self.settings.gemini_api_key})
        except httpx.HTTPError as exc:
            raise GeminiError(f"Gemini request failed: {exc!r}") from exc
        latency = int((time.perf_counter() - t0) * 1000)
        self.state.count_gemini_request()  # it reached Google, so it counts against the free tier

        if r.status_code == 429:
            self.state.mark_gemini_exhausted()
            raise GeminiUnavailable("Gemini quota exhausted (HTTP 429)")
        if r.status_code >= 400:
            raise GeminiError(f"Gemini HTTP {r.status_code}: {_err_msg(r)}")
        try:
            data = r.json()
        except ValueError as exc:
            raise GeminiError("Gemini returned non-JSON") from exc

        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
            raise GeminiError(f"Gemini returned no answer ({reason})")
        parts_out = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(p.get("text", "") for p in parts_out if not p.get("thought")).strip()
        if not text:
            raise GeminiError(f"Gemini returned empty text (finishReason={cands[0].get('finishReason')})")
        um = data.get("usageMetadata") or {}
        return GeminiResult(
            text=text,
            model=self.model,
            input_tokens=int(um.get("promptTokenCount") or 0),
            output_tokens=int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0),
            latency_ms=latency,
        )


def _err_msg(r: httpx.Response) -> str:
    try:
        return str((r.json().get("error") or {}).get("message", ""))[:300]
    except ValueError:
        return r.text[:300]
