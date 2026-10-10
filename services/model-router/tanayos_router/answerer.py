"""Answer chain for non-coding intents (see docs/CONTRACTS.md "External answer chain").

  simple_question / file_organization / research / other -> local qwen3:8b (-> Gemini if allowed)
  general_question                                        -> Gemini -> local
  image_question                                          -> Gemini vision -> local vision -> ChatGPT handoff

The answerer only produces text; it never edits files or runs commands.

Fallback awareness: every answer records which model actually answered and, when the preferred provider failed
(Gemini 503/429/404, Ollama down), a "model.fallback" record {from, to, reason, note} — kept in a module-level ring
buffer (recent_fallbacks) and handed to listeners (add_fallback_listener; the orchestrator's doctor publishes them
on its event bus). provider_health() summarizes per-provider health for GET /api/integrations/doctor/models."""
from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment, ModelInfo, RouterDecision, UsageRecord

from .gemini import GeminiClient, GeminiError, GeminiResult, GeminiUnavailable, gemini_health
from .ollama import LocalResult, OllamaError, OllamaProvider, OllamaUnavailable, ollama_health
from .settings import Settings, coerce_settings
from .state import RouterState

UsageSink = Callable[[UsageRecord], Awaitable[None]]
HANDOFF_URL = "https://chatgpt.com/"

_SYSTEM = (
    "You are TanayOS, Tanay's local assistant. Answer directly and concisely in Markdown: "
    "lead with the answer, keep it under ~150 words unless asked for more, and never narrate "
    "your reasoning or plan (no 'We are going to...'). "
    "You cannot edit files or run commands; if a code change is needed, describe it and suggest "
    "asking TanayOS to start a coding agent."
)
_FILE_ORG_HINT = (
    " For file organization, propose a plan (folders, naming, which files go where) as a list; "
    "never claim you moved or deleted anything."
)


@dataclass
class AnswerResult:
    text: str
    provider: str  # "ollama:qwen3:8b" | "gemini:<model>" | "handoff" | "none"
    handoff_url: str | None = None
    usage: UsageRecord | None = None
    attempts: list[str] = field(default_factory=list)  # e.g. ["gemini: quota exhausted", ...]
    answered_by: str = ""  # the model that actually answered ("qwen3:4b-instruct", "gemini-3.8-flash", "")
    fallback: dict | None = None  # the model.fallback record when the preferred provider failed
    note: str = ""  # e.g. "gemini-3.5-flash overloaded (503) → answered by local Qwen (qwen3:4b-instruct)"

    @property
    def provider_info(self) -> dict:
        return {"provider": self.provider, "answered_by": self.answered_by, "note": self.note,
                "fallback": self.fallback}


# ---------- fallback awareness (module level: shared by every answerer in the process) ----------
FALLBACK_EVENTS: deque[dict] = deque(maxlen=50)
_LISTENERS: list[Callable[[dict], Any]] = []
_PREFERRED_OK_AT: dict[str, float] = {}  # "gemini" | "local" -> epoch seconds of the last clean preferred answer
FALLING_BACK_WINDOW_S = 30 * 60
_CURRENT_FAILURES: ContextVar[list[dict] | None] = ContextVar("tanayos_answer_failures", default=None)

_STATUS_WORDS = {
    "overloaded": "overloaded", "quota": "quota exhausted", "retired": "retired (404)", "error": "request error",
    "unreachable": "unreachable", "timeout": "timed out", "blocked": "blocked the prompt", "empty": "empty answer",
    "down": "not running", "unconfigured": "no API key", "missing": "model not pulled",
}


def add_fallback_listener(fn: Callable[[dict], Any]) -> Callable[[], None]:
    """fn(event) — sync or async. Returns an unsubscribe function."""
    _LISTENERS.append(fn)

    def remove() -> None:
        if fn in _LISTENERS:
            _LISTENERS.remove(fn)
    return remove


def recent_fallbacks(limit: int = 20) -> list[dict]:
    return [dict(e) for e in list(FALLBACK_EVENTS)[-limit:]][::-1]  # newest first


def unpublished_fallbacks() -> list[dict]:
    """Events no listener has seen yet (oldest first); marks them published."""
    out = []
    for e in FALLBACK_EVENTS:
        if not e.get("published"):
            e["published"] = True
            out.append(dict(e))
    return out


def reset_fallbacks() -> None:
    FALLBACK_EVENTS.clear()
    _PREFERRED_OK_AT.clear()


def falling_back() -> dict | None:
    """The latest fallback if answers are *currently* falling back (no clean preferred answer since, < 30 min)."""
    if not FALLBACK_EVENTS:
        return None
    last = FALLBACK_EVENTS[-1]
    if time.time() - last.get("ts", 0) > FALLING_BACK_WINDOW_S:
        return None
    if _PREFERRED_OK_AT.get(last.get("preferred", ""), 0) > last.get("ts", 0):
        return None
    return dict(last)


def provider_health() -> dict:
    cur = falling_back()
    return {
        "gemini": gemini_health(),
        "ollama": ollama_health(),
        "falling_back": cur is not None,
        "fallback": cur,
        "recent_fallbacks": recent_fallbacks(),
    }


def _label(provider: str) -> str:
    if provider.startswith("ollama:"):
        model = provider.split(":", 1)[1]
        return f"local Qwen ({model})" if model.lower().startswith("qwen") else f"local {model}"
    if provider.startswith("gemini:"):
        return provider.split(":", 1)[1]
    if provider == "handoff":
        return "ChatGPT handoff"
    return "no model"


def _failure_text(f: dict) -> str:
    word = _STATUS_WORDS.get(f.get("status", ""), f.get("status", "failed"))
    code = f.get("code")
    if f.get("status") == "overloaded" and code:
        word = f"overloaded ({code})"
    elif f.get("status") == "quota" and code:
        word = f"quota exhausted ({code})"
    return f"{f.get('model', '?')} {word}"


async def _notify(event: dict) -> None:
    if not _LISTENERS:
        return
    event_copy = dict(event)
    delivered = False
    for fn in list(_LISTENERS):
        try:
            r = fn(event_copy)
            if asyncio.iscoroutine(r):
                await r
            delivered = True
        except Exception as exc:  # a broken listener must never break answering
            print(f"[model-router] fallback listener error: {exc!r}")
    if delivered:
        event["published"] = True


class ChainAnswerer:
    def __init__(
        self,
        settings: Settings,
        *,
        usage_sink: UsageSink | None = None,
        provider: OllamaProvider | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.usage_sink = usage_sink
        self.state = RouterState(settings.state_file, settings.gemini_daily_limit)
        self.local = provider or OllamaProvider(settings, transport=transport)
        self.gemini = GeminiClient(settings, self.state, transport=transport)

    # ---------- public ----------
    async def answer(
        self,
        message: str,
        decision: RouterDecision,
        *,
        context: str = "",
        attachments: list[ChatAttachment] | None = None,
    ) -> AnswerResult:
        failures: list[dict] = []
        token = _CURRENT_FAILURES.set(failures)  # per-task, so concurrent answers don't mix
        try:
            res = await self._answer(message, decision, context=context, attachments=attachments)
        finally:
            _CURRENT_FAILURES.reset(token)
        await self._track(res, decision, attachments, failures)
        return res

    async def _answer(
        self,
        message: str,
        decision: RouterDecision,
        *,
        context: str = "",
        attachments: list[ChatAttachment] | None = None,
    ) -> AnswerResult:
        images = [a for a in (attachments or []) if a.kind == "image"]
        prompt = self._prompt(message, context)
        system = _SYSTEM + (_FILE_ORG_HINT if decision.intent == "file_organization" else "")
        attempts: list[str] = []

        if decision.intent == "image_question" or images:
            if images:
                return await self._image_chain(prompt, system, images, decision, attempts)
            attempts.append("image_question without an image attachment")

        if decision.intent == "general_question" or decision.intent == "image_question":
            r = await self._try_gemini(prompt, system, None, decision, attempts)
            if r:
                return r
            r = await self._try_local(prompt, system, decision, attempts)
            if r:
                return r
        else:  # simple_question, file_organization, research, anything else
            r = await self._try_local(prompt, system, decision, attempts)
            if r:
                return r
            if self.settings.allow_cloud_fallback:
                r = await self._try_gemini(prompt, system, None, decision, attempts)
                if r:
                    return r
        return AnswerResult(
            text=(
                "No model is available right now. Local Ollama isn't reachable"
                + ("" if self.gemini.configured else " and GEMINI_API_KEY isn't set")
                + ". Start Ollama (`ollama serve`, then `ollama pull "
                + self.settings.local_model
                + "`) and try again.\n\nDetails: " + "; ".join(attempts)
            ),
            provider="none",
            attempts=attempts,
        )

    # ---------- fallback tracking ----------
    def _fail(self, f: dict) -> None:
        lst = _CURRENT_FAILURES.get()
        if lst is not None:
            lst.append(f)

    async def _track(
        self, res: AnswerResult, decision: RouterDecision, attachments: list[ChatAttachment] | None,
        failures: list[dict],
    ) -> None:
        images = any(a.kind == "image" for a in (attachments or []))
        preferred = "gemini" if (images or decision.intent in ("general_question", "image_question")) else "local"
        p = res.provider or ""
        res.answered_by = p.split(":", 1)[1] if ":" in p else ""
        # missing Gemini key is configuration (the doctor reports it), not a live fallback
        real = [f for f in failures if f.get("status") != "unconfigured"]
        if not real:
            if p.startswith("gemini:" if preferred == "gemini" else "ollama:"):
                _PREFERRED_OK_AT[preferred] = time.time()
            return
        reason = ", ".join(dict.fromkeys(_failure_text(f) for f in real))
        note = f"{reason} → answered by {_label(p)}" if p not in ("none", "") else f"{reason} → no model could answer"
        event = {
            "id": f"fb-{uuid.uuid4().hex[:8]}",
            "at": datetime.now(timezone.utc).isoformat(),
            "ts": time.time(),
            "preferred": preferred,
            "from": real[0].get("model"),
            "to": res.answered_by or p,
            "provider": p,
            "reason": reason,
            "note": note,
            "failures": real,
            "intent": decision.intent,
            "project_id": decision.project,
            "published": False,
        }
        res.fallback = {k: v for k, v in event.items() if k not in ("published", "ts")}
        res.note = note
        FALLBACK_EVENTS.append(event)
        await _notify(event)

    async def models(self) -> list[ModelInfo]:
        out = await self.local.list_models()
        for m in out:
            req, tok = self.state.model_stats(f"ollama:{m.name}")
            m.requests_today, m.tokens_today = req, tok
        req, tok = self.state.model_stats(f"gemini:{self.gemini.model}")
        out.append(
            ModelInfo(
                provider="gemini",
                name=self.gemini.model,
                available=self.gemini.available(),
                requests_today=req,
                tokens_today=tok,
                quota_used_today=self.state.gemini_used(),
                quota_limit=self.settings.gemini_daily_limit,
            )
        )
        return out

    # ---------- chains ----------
    async def _image_chain(
        self, prompt: str, system: str, images: list[ChatAttachment], decision: RouterDecision, attempts: list[str]
    ) -> AnswerResult:
        r = await self._try_gemini(prompt, system, images, decision, attempts)
        if r:
            return r
        vision = self.settings.local_vision_model
        if vision and await self.local.has_model(vision):
            try:
                res = await self.local.chat(
                    OllamaProvider._messages(prompt, system, images), model=vision,
                    keep_alive="2m",  # don't keep a 2nd big model resident on a 16GB machine
                )
                return await self._local_result(res, decision, "vision")
            except OllamaError as exc:
                attempts.append(f"local vision {vision}: {exc}")
                self._fail({"model": f"local {vision}", "status": "error", "detail": str(exc)[:160]})
        else:
            attempts.append(f"local vision model {vision} not available")
            self._fail({"model": f"local {vision}", "status": "missing", "detail": "vision model not available"})
        return AnswerResult(
            text=(
                "I can't read this image right now: no free vision provider is available "
                f"({'; '.join(attempts)}). You can ask ChatGPT instead — paste the image and your "
                f"question there: {HANDOFF_URL}"
            ),
            provider="handoff",
            handoff_url=HANDOFF_URL,
            attempts=attempts,
        )

    async def _try_gemini(
        self, prompt: str, system: str, images: list[ChatAttachment] | None,
        decision: RouterDecision, attempts: list[str],
    ) -> AnswerResult | None:
        first = self.gemini.models[0] if self.gemini.models else "gemini"
        if not self.gemini.available():
            attempts.append(f"gemini: {self.gemini.unavailable_reason()}")
            self._fail({"model": first, "status": "unconfigured" if not self.gemini.configured else "quota",
                        "detail": self.gemini.unavailable_reason()})
            return None
        try:
            res = await self.gemini.generate(prompt, system, images=images)
        except GeminiError as exc:  # GeminiUnavailable included
            attempts.append(f"gemini: {exc}")
            for f in getattr(exc, "failures", None) or [{"model": first, "status": "error", "detail": str(exc)}]:
                self._fail(f)
            return None
        for f in res.skipped:  # e.g. gemini-3.5-flash 503 -> answered by gemini-3.8-flash
            self._fail(f)
        return await self._gemini_result(res, decision, "vision" if images else "chat", attempts)

    async def _try_local(
        self, prompt: str, system: str, decision: RouterDecision, attempts: list[str]
    ) -> AnswerResult | None:
        try:
            # Cap length: a local model on a laptop writes ~10-20 tokens/s, so long answers mean long waits.
            res = await self.local.chat(OllamaProvider._messages(prompt, system), num_predict=self.settings.local_answer_max_tokens)
        except OllamaUnavailable:
            attempts.append(f"local {self.local.model}: Ollama not running")
            self._fail({"model": f"local {self.local.model}", "status": "down", "detail": "Ollama not running"})
            return None
        except OllamaError as exc:
            attempts.append(f"local {self.local.model}: {exc}")
            self._fail({"model": f"local {self.local.model}",
                        "status": "missing" if "not found" in str(exc).lower() else "error", "detail": str(exc)[:160]})
            return None
        if not res.text:
            attempts.append(f"local {self.local.model}: empty answer")
            self._fail({"model": f"local {self.local.model}", "status": "empty", "detail": "empty answer"})
            return None
        r = await self._local_result(res, decision, "chat")
        r.attempts = attempts
        return r

    # ---------- results + usage ----------
    async def _local_result(self, res: LocalResult, decision: RouterDecision, kind: str) -> AnswerResult:
        usage = UsageRecord(
            provider="ollama", model=res.model, kind=kind, project_id=decision.project,
            input_tokens=res.input_tokens, output_tokens=res.output_tokens, cost_usd=0.0,
            latency_ms=res.latency_ms,
        )
        self.state.record_model(f"ollama:{res.model}", res.input_tokens + res.output_tokens)
        await self._emit(usage)
        return AnswerResult(text=res.text, provider=f"ollama:{res.model}", usage=usage)

    async def _gemini_result(
        self, res: GeminiResult, decision: RouterDecision, kind: str, attempts: list[str]
    ) -> AnswerResult:
        usage = UsageRecord(
            provider="gemini", model=res.model, kind=kind, project_id=decision.project,
            input_tokens=res.input_tokens, output_tokens=res.output_tokens, cost_usd=0.0,
            latency_ms=res.latency_ms,
        )
        self.state.record_model(f"gemini:{res.model}", res.input_tokens + res.output_tokens)
        await self._emit(usage)
        return AnswerResult(text=res.text, provider=f"gemini:{res.model}", usage=usage, attempts=attempts)

    async def _emit(self, usage: UsageRecord) -> None:
        if self.usage_sink is None:
            return
        try:
            await self.usage_sink(usage)
        except Exception as exc:  # a broken sink must never break answering
            print(f"[model-router] usage_sink error: {exc!r}")

    def _prompt(self, message: str, context: str) -> str:
        context = (context or "").strip()
        if not context:
            return message
        cap = self.settings.max_context_chars
        if len(context) > cap:
            context = context[:cap] + "\n…(context truncated)"
        return f"Context:\n{context}\n\nQuestion:\n{message}"


def build_answerer(
    settings: Any = None,
    usage_sink: UsageSink | None = None,
    *,
    provider: OllamaProvider | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ChainAnswerer:
    return ChainAnswerer(coerce_settings(settings), usage_sink=usage_sink, provider=provider, transport=transport)
