"""Hybrid intent router + execution-tier router.

Intent routing: deterministic rules first, Gemini Flash-Lite second, local Ollama if Gemini fails.
Execution routing: FREE_STACK vs CODEX_PRIORITY JSON, with the same Gemini → Ollama fallback.
"""
from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, get_args

from tanayos_core.models import Intent, ProjectConfig, RouterDecision, UsageRecord

from .gemini import GeminiClient, GeminiError, GeminiResult, GeminiUnavailable
from .key_manager import is_auth_error, is_rate_limited, is_timeout_error
from .ollama import OllamaError, OllamaProvider
from .rules import (
    CONFIDENT,
    ClassRef,
    apply_rules,
    enforce_change_requests,
    make_decision,
    mentioned_project,
    route_class,
)
from .settings import Settings, coerce_settings
from .state import RouterState

UsageSink = Callable[[UsageRecord], Awaitable[None]]
History = Sequence[tuple[str, str]]  # [(role, text)] oldest first; role is "user" | "assistant"
HISTORY_NOTE = "Earlier conversation (resolve references like 'that', 'it', 'yes' using it):"
HISTORY_CHARS = 200
CURRENT_HINT = "The current chat is about {name} ({id}). Only pick a different project if the message clearly refers to it."
# intents that inherit the chat's project when the message names none
STICKY_INTENTS = ("coding_task", "simple_question", "research", "file_organization", "command", "image_question")
INTENTS: list[str] = list(get_args(Intent))
_STATEY = re.compile(r"\b(my|the|active|running)\s+(agents?|tasks?)\b|\b(agents?|tasks?)\b.*\b(running|blocked|active|doing|status)\b", re.I)

_SYSTEM = (
    "You route chat messages for a developer's personal command center. Reply with JSON only.\n"
    "Intents:\n"
    "- coding_task: change/fix/build code in one of the projects (a coding agent will do it)\n"
    "- system_query: state of running agents, tasks, projects, what is blocked\n"
    "- usage_query: Gemini/Groq/Codex/model usage, tokens, limits\n"
    "- command: start/stop/open something (servers, agents)\n"
    "- simple_question: a question about one of the projects (answered by Gemini)\n"
    "- general_question: world knowledge, homework, math, anything not about the projects\n"
    "- file_organization: organize/sort/clean up files or folders\n"
    "- research: multi-source research or comparison\n"
    "project = one of the project ids below, or \"none\".\n"
    "Projects:\n{projects}"
)

TargetTier = Literal["FREE_STACK", "CODEX_PRIORITY"]
FREE_STACK_MODELS = ("gemini_flash", "groq_llama_70b", "codestral")
GEMINI_ROUTER_MODEL = "gemini-3.5-flash-lite"
CODEX_OVERRIDE_RE = re.compile(r"(?:^|\s)(?:#codex|--codex)(?:\s|$)", re.IGNORECASE)
CODEX_HINT_RE = re.compile(
    r"\b(multi[- ]file|systemic|architecture|"
    r"wide[- ]ranging\s+refactor|refactor(ing)?\s+(the\s+)?(whole|entire))\b",
    re.IGNORECASE,
)
EXECUTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "target_tier": {"type": "string", "enum": ["FREE_STACK", "CODEX_PRIORITY"]},
        "target_model": {"type": "string"},
        "reasoning": {"type": "string"},
    },
    "required": ["target_tier", "target_model", "reasoning"],
}
EXECUTION_SYSTEM = (
    "You route coding work for TanayOS. Reply with JSON only matching "
    '{"target_tier": "FREE_STACK" | "CODEX_PRIORITY", "target_model": "string", "reasoning": "string"}.\n'
    "FREE_STACK is the default: single-file edits, quick functions, unit tests, and large repo scans. "
    "Valid target_model values for FREE_STACK: gemini_flash, groq_llama_70b, codestral.\n"
    "CODEX_PRIORITY is reserved for complex multi-file refactoring, systemic bug fixes, or an explicit "
    "user --codex / #codex flag. For CODEX_PRIORITY set target_model to \"codex\".\n"
    "Prefer FREE_STACK with gemini_flash unless the task clearly needs Codex."
)


@dataclass
class ExecutionDecision:
    target_tier: TargetTier
    target_model: str
    reasoning: str
    decided_by: str = "gemini"

    def as_json(self) -> dict[str, str]:
        return {
            "target_tier": self.target_tier,
            "target_model": self.target_model,
            "reasoning": self.reasoning,
        }


def wants_codex(prompt: str, *, flag: bool = False) -> bool:
    if flag:
        return True
    return bool(CODEX_OVERRIDE_RE.search(prompt or ""))


def _normalize_execution(raw: dict[str, Any], *, decided_by: str) -> ExecutionDecision:
    required = {"target_tier", "target_model", "reasoning"}
    if set(raw) != required:
        raise ValueError(f"router JSON keys must be exactly {sorted(required)}")
    tier = str(raw["target_tier"]).strip().upper()
    if tier not in ("FREE_STACK", "CODEX_PRIORITY"):
        raise ValueError(f"invalid target_tier: {tier!r}")
    model = str(raw["target_model"]).strip()
    reason = str(raw.get("reasoning") or "").strip()[:500]
    if tier == "CODEX_PRIORITY":
        if model != "codex":
            raise ValueError("CODEX_PRIORITY target_model must be 'codex'")
    elif model not in FREE_STACK_MODELS:
        raise ValueError(f"invalid FREE_STACK target_model: {model!r}")
    return ExecutionDecision(tier, model, reason or "classified", decided_by=decided_by)  # type: ignore[arg-type]


def heuristic_execution(prompt: str) -> ExecutionDecision:
    if wants_codex(prompt) or CODEX_HINT_RE.search(prompt or ""):
        return ExecutionDecision(
            "CODEX_PRIORITY", "codex",
            "heuristic: complex multi-file or systemic work",
            decided_by="rules",
        )
    return ExecutionDecision(
        "FREE_STACK", "gemini_flash",
        "heuristic: default single-file / tests / scan to the free stack",
        decided_by="rules",
    )


def _new_google_client(api_key: str) -> Any:
    """Create one SDK client; `_google_client` retains its HTTPS pool between routes."""
    import httpx
    from google import genai  # type: ignore
    from google.genai import types  # type: ignore

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            client_args={
                "limits": httpx.Limits(
                    max_connections=10,
                    max_keepalive_connections=5,
                    keepalive_expiry=600.0,
                )
            }
        ),
    )


@lru_cache(maxsize=8)
def _google_client(api_key: str) -> Any:
    return _new_google_client(api_key)


def _gemini_sdk_json(prompt: str, api_key: str, model: str = GEMINI_ROUTER_MODEL) -> dict[str, Any]:
    """Primary router call via a cached Google SDK client with structured JSON output."""
    from google.genai import types  # type: ignore

    client = _google_client(api_key)
    resp = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=EXECUTION_SYSTEM,
            response_mime_type="application/json",
            response_json_schema=EXECUTION_SCHEMA,
            temperature=0,
            max_output_tokens=128,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL),
            http_options=types.HttpOptions(timeout=30_000),
        ),
    )
    text = (getattr(resp, "text", None) or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Gemini router returned non-object JSON")
    return value


async def classify_execution(
    prompt: str,
    path: str | None = None,
    *,
    settings: Any = None,
    force_codex: bool = False,
    gemini: GeminiClient | None = None,
    ollama: OllamaProvider | None = None,
) -> ExecutionDecision:
    """Pick FREE_STACK vs CODEX_PRIORITY. Gemini Flash-Lite first, Ollama on failure."""
    if wants_codex(prompt, flag=force_codex):
        return ExecutionDecision(
            "CODEX_PRIORITY", "codex",
            "explicit --codex flag or #codex directive; bypassed the model router",
            decided_by="override",
        )
    s = coerce_settings(settings)
    user = prompt if not path else f"Working directory: {path}\n\n{prompt}"
    # 1. Gemini SDK, then REST JSON generateContent
    try:
        raw = await _gemini_execution_json(user, s, gemini)
        return _normalize_execution(raw, decided_by="gemini")
    except Exception as exc:
        print(f"[model-router] Gemini execution router failed ({exc!r}); falling back to Ollama")
    # 2. Local Ollama structured JSON
    try:
        raw = await _ollama_execution_json(user, s, ollama)
        return _normalize_execution(raw, decided_by="ollama")
    except Exception as exc:
        print(f"[model-router] Ollama execution router failed ({exc!r}); using heuristic")
    return heuristic_execution(prompt)


async def _gemini_execution_json(prompt: str, settings: Settings, client: GeminiClient | None) -> dict[str, Any]:
    if client is not None:
        result = await client.generate(
            prompt,
            EXECUTION_SYSTEM,
            max_output_tokens=128,
            thinking_level="MINIMAL",
            response_mime_type="application/json",
            response_schema=EXECUTION_SCHEMA,
        )
        return HybridRouter._gemini_json(result)
    keys = list(getattr(settings, "gemini_api_keys", None) or [])
    if not keys and settings.gemini_api_key:
        keys = [settings.gemini_api_key]
    last: BaseException | None = None
    for i, key in enumerate(keys):
        try:
            return await _to_thread(_gemini_sdk_json, prompt, key, settings.gemini_router_model)
        except ImportError:
            break
        except Exception as exc:
            last = exc
            if (is_rate_limited(exc) or is_auth_error(exc)) and i + 1 < len(keys):
                continue
            if is_timeout_error(exc) or is_auth_error(exc) or is_rate_limited(exc):
                break
            break
    gem = GeminiClient(
        settings,
        RouterState(settings.state_file, settings.gemini_daily_limit),
        models=settings.gemini_router_model,
    )
    result = await gem.generate(
        prompt,
        EXECUTION_SYSTEM,
        max_output_tokens=128,
        thinking_level="MINIMAL",
        response_mime_type="application/json",
        response_schema=EXECUTION_SCHEMA,
    )
    return HybridRouter._gemini_json(result)


async def _ollama_execution_json(prompt: str, settings: Settings, client: OllamaProvider | None) -> dict[str, Any]:
    provider = client or OllamaProvider(settings)
    model = settings.local_model
    # Prefer qwen2.5* if the configured name already is one; otherwise use LOCAL_MODEL as-is.
    return await provider.classify_messages(
        [
            {"role": "system", "content": EXECUTION_SYSTEM},
            {"role": "user", "content": prompt[:4000]},
        ],
        EXECUTION_SCHEMA,
    )


async def _to_thread(fn: Callable[..., Any], *args: Any) -> Any:
    import asyncio
    return await asyncio.to_thread(fn, *args)


_FEW_SHOT: list[tuple[str, dict]] = [
    ("the leaderboard page in pantheon loads slowly, can you look into it",
     {"intent": "coding_task", "project": "pantheon"}),
    ("how does the reward function in racing generations work?",
     {"intent": "simple_question", "project": "racing-generations"}),
    ("who won the 2018 world cup",
     {"intent": "general_question", "project": "none"}),
]


def _project_lines(projects: list[ProjectConfig]) -> str:
    lines = []
    for p in projects:
        aliases = ", ".join(a for a in p.aliases[:6] if a.lower() != p.id)
        desc = (p.description or "")[:70]
        lines.append(f"- {p.id}: {p.name}. {desc} (aliases: {aliases})")
    return "\n".join(lines)


def _schema(projects: list[ProjectConfig]) -> dict:
    return {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": INTENTS},
            "project": {"type": "string", "enum": [p.id for p in projects] + ["none"]},
        },
        # Only two short fields: on an M1, every generated token costs ~0.1-0.2s, so the title and
        # reason are derived deterministically instead of generated.
        "required": ["intent", "project"],
    }


class HybridRouter:
    def __init__(
        self,
        settings: Settings,
        provider: GeminiClient | OllamaProvider | None = None,
        usage_sink: UsageSink | None = None,
    ) -> None:
        self.settings = settings
        self.provider = provider or GeminiClient(
            settings,
            RouterState(settings.state_file, settings.gemini_daily_limit),
            models=settings.gemini_router_model,
        )
        self._ollama = None if isinstance(self.provider, OllamaProvider) else OllamaProvider(settings)
        self.usage_sink = usage_sink
        self.last_llm_latency_ms: int | None = None

    async def route(
        self, message: str, projects: list[ProjectConfig], *, has_image: bool = False,
        history: History | None = None, current_project: str | ProjectConfig | None = None,
        classes: Sequence[ClassRef] | None = None, current_class: str | ClassRef | None = None,
    ) -> RouterDecision:
        """`history`: earlier turns of this conversation, oldest first (only used by the LLM step).
        `current_project`: the project of the chat the message was typed in. Messages that don't clearly name another
        project stay on it (follow-ups like "and make the buttons bigger too").
        `classes` / `current_class`: the user's courses and the class chat the message was typed in. Messages naming a
        course ("cs373", "data mining") or typed in a class chat (naming no project) are class decisions
        (deterministic; `tools` carries "class:<id>"): homework questions -> general_question (Gemini, with the
        class directions), work in the class folder -> coding_task."""
        if classes:
            cls = route_class(message, projects, list(classes), current_class=current_class, has_image=has_image)
            if cls is not None:
                return cls
        current = self._resolve(current_project, projects)
        rules = apply_rules(message, projects, has_image=has_image, current_project=current)
        if _STATEY.search(message) and rules.intent == "general_question":
            return make_decision(
                "system_query", project=current, message=message, confidence=0.9,
                reason="asks about running agents / tasks / project state", decided_by="rules",
            )
        if rules.confidence >= CONFIDENT:
            return rules

        llm = await self._ask_llm(message, projects, has_image=has_image, history=history, current=current)
        if llm is not None:
            return llm if has_image else enforce_change_requests(llm, message, projects, current)
        fb = self._fallback(message, projects, rules, has_image=has_image, current=current)
        return fb if has_image else enforce_change_requests(fb, message, projects, current)

    @staticmethod
    def _resolve(current: str | ProjectConfig | None, projects: list[ProjectConfig]) -> ProjectConfig | None:
        if current is None:
            return None
        cid = current.id if isinstance(current, ProjectConfig) else str(current)
        return next((p for p in projects if p.id == cid), None)

    async def warm(self, projects: list[ProjectConfig]) -> None:
        """Prime an injected Ollama provider in tests/legacy callers; Gemini needs no warm-up."""
        if isinstance(self.provider, GeminiClient):
            return
        try:
            # loading the model from disk can take longer than a normal routing call
            await self.provider.classify_messages(self._messages("hi", projects), _schema(projects), timeout=180)
        except Exception as exc:
            print(f"[model-router] warm-up skipped: {exc!r}")

    def _messages(
        self, message: str, projects: list[ProjectConfig], history: History | None = None,
        current: ProjectConfig | None = None,
    ) -> list[dict[str, Any]]:
        # Fixed prefix first (system + few-shot) so Ollama's prompt cache covers it; history goes after.
        msgs: list[dict[str, Any]] = [
            {"role": "system", "content": _SYSTEM.format(projects=_project_lines(projects))}
        ]
        for q, a in _FEW_SHOT:
            msgs.append({"role": "user", "content": q})
            msgs.append({"role": "assistant", "content": json.dumps(a)})
        turns = self._history_turns(history)
        if turns:
            msgs.append({"role": "system", "content": HISTORY_NOTE})
            msgs.extend(turns)
            msgs.append({"role": "system", "content": "Now classify the latest message:"})
        if current is not None:  # after the cached prefix (and history), right before the message
            msgs.append({"role": "system", "content": CURRENT_HINT.format(name=current.name, id=current.id)})
        msgs.append({"role": "user", "content": message[:1500]})
        return msgs

    def _history_turns(self, history: History | None) -> list[dict[str, str]]:
        n = int(getattr(self.settings, "router_history_messages", 6) or 0)
        if not history or n <= 0:
            return []
        out = []
        for role, text in list(history)[-n:]:
            role = "assistant" if role == "assistant" else "user"
            t = " ".join(str(text or "").split())
            if not t:
                continue
            if len(t) > HISTORY_CHARS:
                t = t[: HISTORY_CHARS - 1] + "…"
            out.append({"role": role, "content": t})
        return out

    # ---- llm ----
    async def _ask_llm(
        self, message: str, projects: list[ProjectConfig], *, has_image: bool, history: History | None = None,
        current: ProjectConfig | None = None,
    ) -> RouterDecision | None:
        msgs = self._messages(message, projects, history, current)
        schema = _schema(projects)
        t0 = time.perf_counter()
        result: Any = None
        raw: dict | None = None
        try:
            if isinstance(self.provider, GeminiClient):
                try:
                    result = await self.provider.generate(
                        json.dumps(msgs[1:], ensure_ascii=False),
                        msgs[0]["content"] + "\nReturn one JSON object matching this schema:\n" +
                        json.dumps(schema, ensure_ascii=False),
                        max_output_tokens=64,
                        thinking_level="MINIMAL",
                        response_mime_type="application/json",
                        response_schema=schema,
                    )
                    raw = self._gemini_json(result)
                except (GeminiError, GeminiUnavailable) as exc:
                    print(f"[model-router] Gemini router failed ({exc}); falling back to Ollama")
                    raw, result = await self._ask_ollama(msgs, schema)
                except Exception as exc:
                    if is_timeout_error(exc) or is_rate_limited(exc) or is_auth_error(exc):
                        print(f"[model-router] Gemini router failed ({exc!r}); falling back to Ollama")
                        raw, result = await self._ask_ollama(msgs, schema)
                    else:
                        raise
            else:
                raw, result = await self._ask_ollama(msgs, schema, provider=self.provider)
        except (GeminiError, OllamaError) as exc:
            print(f"[model-router] model routing unavailable, using fallback: {exc}")
            return None
        except Exception as exc:  # anything odd from the model -> fallback, never crash chat
            print(f"[model-router] LLM routing error: {exc!r}")
            return None
        if raw is None:
            return None
        self.last_llm_latency_ms = int((time.perf_counter() - t0) * 1000)
        await self._record_usage(result)
        return self._validate(raw, message, projects, has_image=has_image, current=current)

    async def _ask_ollama(
        self,
        msgs: list[dict[str, Any]],
        schema: dict,
        provider: OllamaProvider | None = None,
    ) -> tuple[dict, Any]:
        ollama = provider or self._ollama
        if ollama is None:
            raise OllamaError("no Ollama fallback configured")
        raw = await ollama.classify_messages(msgs, schema)
        return raw, ollama.last_result

    @staticmethod
    def _gemini_json(result: GeminiResult) -> dict:
        text = result.text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
        value = json.loads(text)
        if not isinstance(value, dict):
            raise ValueError("Gemini router returned non-object JSON")
        return value

    def _validate(
        self, raw: dict, message: str, projects: list[ProjectConfig], *, has_image: bool,
        current: ProjectConfig | None = None,
    ) -> RouterDecision | None:
        intent = str(raw.get("intent", "")).strip()
        if intent not in INTENTS:
            return None
        by_id = {p.id: p for p in projects}
        pid = str(raw.get("project") or "none").strip().lower()
        project = by_id.get(pid)
        # Prefer a project literally mentioned in the message over the model's guess.
        mentioned = mentioned_project(message, projects, current)
        if mentioned is not None:
            project = mentioned
        elif current is not None:
            if project is None and (intent in STICKY_INTENTS or has_image):
                project = current  # sticky: the chat's project
            elif intent == "general_question" and project is not None and project.id == current.id:
                project = None  # "what's the capital of france" in a project chat: no project forced on it
            # a *different* unnamed project is kept: the chat suggests moving there (it never moves on its own)
        try:
            conf = max(0.0, min(1.0, float(raw.get("confidence", 0.7))))
        except (TypeError, ValueError):
            conf = 0.6
        reason = str(raw.get("reason") or "").strip()[:120] or "classified by router"
        title = str(raw.get("task_title") or "").strip()[:80] or None

        if has_image and intent != "coding_task":
            intent = "image_question"
        if intent == "coding_task" and project is None:
            # No project -> no agent to launch; answer instead (code in text only, never edits).
            intent, reason = "general_question", reason + " (coding but no project matched)"
        if intent == "simple_question" and project is None:
            intent = "general_question"
        return make_decision(
            intent, project=project, message=message, confidence=conf, reason=reason,
            decided_by="llm", task_title=title,
        )

    async def _record_usage(self, res: GeminiResult | Any | None) -> None:
        if res is None or self.usage_sink is None:
            return
        try:
            is_gemini = isinstance(self.provider, GeminiClient)
            await self.usage_sink(
                UsageRecord(provider="gemini" if is_gemini else "ollama", model=res.model, kind="classify",
                            input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                            latency_ms=res.latency_ms)
            )
        except Exception as exc:
            print(f"[model-router] usage_sink error: {exc!r}")

    # ---- fallback ----
    def _fallback(
        self, message: str, projects: list[ProjectConfig], rules: RouterDecision, *, has_image: bool,
        current: ProjectConfig | None = None,
    ) -> RouterDecision:
        named = mentioned_project(message, projects, current)
        project = named or current
        if named is None and current is not None and rules.intent == "general_question" and rules.confidence >= 0.85:
            project = None  # clearly general (math) even inside a project chat
        if has_image:
            intent = "image_question"
        elif rules.intent in ("coding_task", "research", "file_organization", "command") and rules.confidence >= 0.6:
            intent = rules.intent
        elif _STATEY.search(message):
            intent = "system_query"  # mentions agents/tasks/running state: answer from state, not an LLM
        elif project is not None:
            intent = "simple_question"
        else:
            intent = "general_question"
        return make_decision(
            intent, project=project, message=message, confidence=min(rules.confidence, 0.5),
            reason=f"local model unavailable; rules guess: {rules.reason}", decided_by="fallback",
        )


def build_router(
    settings: Any = None,
    *,
    provider: GeminiClient | OllamaProvider | None = None,
    usage_sink: UsageSink | None = None,
) -> HybridRouter:
    s = coerce_settings(settings)
    return HybridRouter(s, provider=provider, usage_sink=usage_sink)
