"""Hybrid router: deterministic rules first, local LLM (qwen3:8b, structured output) second,
safe fallback last. The router only classifies — it never edits code or runs anything."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, get_args

from tanayos_core.models import Intent, ProjectConfig, RouterDecision, UsageRecord

from .ollama import OllamaError, OllamaProvider
from .rules import CONFIDENT, apply_rules, best_project, enforce_change_requests, make_decision
from .settings import Settings, coerce_settings

UsageSink = Callable[[UsageRecord], Awaitable[None]]
History = Sequence[tuple[str, str]]  # [(role, text)] oldest first; role is "user" | "assistant"
HISTORY_NOTE = "Earlier conversation (resolve references like 'that', 'it', 'yes' using it):"
HISTORY_CHARS = 200
INTENTS: list[str] = list(get_args(Intent))
_STATEY = re.compile(r"\b(my|the|active|running)\s+(agents?|tasks?)\b|\b(agents?|tasks?)\b.*\b(running|blocked|active|doing|status)\b", re.I)

_SYSTEM = (
    "You route chat messages for a developer's personal command center. Reply with JSON only.\n"
    "Intents:\n"
    "- coding_task: change/fix/build code in one of the projects (a coding agent will do it)\n"
    "- system_query: state of running agents, tasks, projects, what is blocked\n"
    "- usage_query: Claude/Gemini/model usage, tokens, limits\n"
    "- command: start/stop/open something (servers, agents)\n"
    "- simple_question: a question about one of the projects (answered locally)\n"
    "- general_question: world knowledge, homework, math, anything not about the projects\n"
    "- file_organization: organize/sort/clean up files or folders\n"
    "- research: multi-source research or comparison\n"
    "project = one of the project ids below, or \"none\".\n"
    "Projects:\n{projects}"
)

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
        provider: OllamaProvider | None = None,
        usage_sink: UsageSink | None = None,
    ) -> None:
        self.settings = settings
        self.provider = provider or OllamaProvider(settings)
        self.usage_sink = usage_sink
        self.last_llm_latency_ms: int | None = None

    async def route(
        self, message: str, projects: list[ProjectConfig], *, has_image: bool = False,
        history: History | None = None,
    ) -> RouterDecision:
        """`history`: earlier turns of this conversation, oldest first (only used by the LLM step)."""
        rules = apply_rules(message, projects, has_image=has_image)
        if rules.confidence >= CONFIDENT:
            return rules

        llm = await self._ask_llm(message, projects, has_image=has_image, history=history)
        if llm is not None:
            return llm if has_image else enforce_change_requests(llm, message, projects)
        fb = self._fallback(message, projects, rules, has_image=has_image)
        return fb if has_image else enforce_change_requests(fb, message, projects)

    async def warm(self, projects: list[ProjectConfig]) -> None:
        """Load the model and prime Ollama's prompt cache with the (fixed) system prompt + examples,
        so the first real message doesn't pay model load + full prompt evaluation."""
        try:
            # loading the model from disk can take longer than a normal routing call
            await self.provider.classify_messages(self._messages("hi", projects), _schema(projects), timeout=180)
        except Exception as exc:
            print(f"[model-router] warm-up skipped: {exc!r}")

    def _messages(
        self, message: str, projects: list[ProjectConfig], history: History | None = None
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
        self, message: str, projects: list[ProjectConfig], *, has_image: bool, history: History | None = None
    ) -> RouterDecision | None:
        msgs = self._messages(message, projects, history)
        t0 = time.perf_counter()
        try:
            raw = await self.provider.classify_messages(msgs, _schema(projects))
        except OllamaError as exc:
            print(f"[model-router] LLM routing unavailable, using fallback: {exc}")
            return None
        except Exception as exc:  # anything odd from the model -> fallback, never crash chat
            print(f"[model-router] LLM routing error: {exc!r}")
            return None
        self.last_llm_latency_ms = int((time.perf_counter() - t0) * 1000)
        await self._record_usage()
        return self._validate(raw, message, projects, has_image=has_image)

    def _validate(
        self, raw: dict, message: str, projects: list[ProjectConfig], *, has_image: bool
    ) -> RouterDecision | None:
        intent = str(raw.get("intent", "")).strip()
        if intent not in INTENTS:
            return None
        by_id = {p.id: p for p in projects}
        pid = str(raw.get("project") or "none").strip().lower()
        project = by_id.get(pid)
        # Prefer a project literally mentioned in the message over the model's guess.
        mentioned = best_project(message, projects)
        if mentioned is not None:
            project = mentioned
        try:
            conf = max(0.0, min(1.0, float(raw.get("confidence", 0.7))))
        except (TypeError, ValueError):
            conf = 0.6
        reason = str(raw.get("reason") or "").strip()[:120] or "classified by local model"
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

    async def _record_usage(self) -> None:
        res = self.provider.last_result
        if res is None or self.usage_sink is None:
            return
        try:
            await self.usage_sink(
                UsageRecord(provider="ollama", model=res.model, kind="classify",
                            input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                            latency_ms=res.latency_ms)
            )
        except Exception as exc:
            print(f"[model-router] usage_sink error: {exc!r}")

    # ---- fallback ----
    def _fallback(
        self, message: str, projects: list[ProjectConfig], rules: RouterDecision, *, has_image: bool
    ) -> RouterDecision:
        project = best_project(message, projects)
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
    provider: OllamaProvider | None = None,
    usage_sink: UsageSink | None = None,
) -> HybridRouter:
    s = coerce_settings(settings)
    return HybridRouter(s, provider=provider, usage_sink=usage_sink)
