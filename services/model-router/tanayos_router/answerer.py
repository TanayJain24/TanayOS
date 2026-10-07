"""Answer chain for non-coding intents (see docs/CONTRACTS.md "External answer chain").

  simple_question / file_organization / research / other -> local qwen3:8b (-> Gemini if allowed)
  general_question                                        -> Gemini -> local
  image_question                                          -> Gemini vision -> local vision -> ChatGPT handoff

The answerer only produces text; it never edits files or runs commands."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from tanayos_core.models import ChatAttachment, ModelInfo, RouterDecision, UsageRecord

from .gemini import GeminiClient, GeminiError, GeminiResult, GeminiUnavailable
from .ollama import LocalResult, OllamaError, OllamaProvider, OllamaUnavailable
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
        else:
            attempts.append(f"local vision model {vision} not available")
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
        if not self.gemini.available():
            attempts.append(f"gemini: {self.gemini.unavailable_reason()}")
            return None
        try:
            res = await self.gemini.generate(prompt, system, images=images)
        except GeminiUnavailable as exc:
            attempts.append(f"gemini: {exc}")
            return None
        except GeminiError as exc:
            attempts.append(f"gemini: {exc}")
            return None
        return await self._gemini_result(res, decision, "vision" if images else "chat", attempts)

    async def _try_local(
        self, prompt: str, system: str, decision: RouterDecision, attempts: list[str]
    ) -> AnswerResult | None:
        try:
            # Cap length: a local model on a laptop writes ~10-20 tokens/s, so long answers mean long waits.
            res = await self.local.chat(OllamaProvider._messages(prompt, system), num_predict=self.settings.local_answer_max_tokens)
        except OllamaUnavailable:
            attempts.append(f"local {self.local.model}: Ollama not running")
            return None
        except OllamaError as exc:
            attempts.append(f"local {self.local.model}: {exc}")
            return None
        if not res.text:
            attempts.append(f"local {self.local.model}: empty answer")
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
