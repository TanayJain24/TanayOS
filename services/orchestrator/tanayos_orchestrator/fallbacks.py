"""Minimal stand-ins used ONLY when `tanayos_router` / `tanayos_agents` can't be imported or built.

- FallbackRouter: deterministic keyword router (decided_by="fallback").
- FallbackAnswerer: says the local model is unavailable (image questions get a ChatGPT handoff).
- FallbackAgentManager: no agents; mutating calls raise AgentManagerUnavailable (-> HTTP 503).
- FallbackUsageMonitor: empty snapshot; run() idles.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

from tanayos_core.interfaces import EventBus
from tanayos_core.models import (
    Agent,
    ChatAttachment,
    ClaudeUsageSnapshot,
    ClaudeUsageWindow,
    ModelInfo,
    ProjectConfig,
    RouterDecision,
    UsageRecord,
)


class AgentManagerUnavailable(RuntimeError):
    pass


# ---------------- router ----------------

_USAGE = re.compile(r"\b(usage|tokens?|quota|limits?|rate limit|how much (claude|gemini))\b", re.I)
_SYSTEM = re.compile(
    r"\b(what('?s| is) running|running agents?|agents?|status|tasks?|what('?s| is) (going on|happening)|active|progress)\b",
    re.I,
)
_CODING = re.compile(
    r"\b(fix|implement|add|refactor|build|debug|write (a |the )?(code|test|function|component)|create|update|"
    r"rename|remove|delete|migrate|optimi[sz]e|bug|feature|test(s)?|lint|deploy|commit)\b",
    re.I,
)
_COMMAND = re.compile(r"^\s*(stop|kill|cancel|restart|start|open|run)\b", re.I)


def match_project(message: str, projects: list[ProjectConfig]) -> str | None:
    text = message.lower()
    best: tuple[int, str] | None = None
    for p in projects:
        for word in {p.id, p.name, *p.aliases}:
            w = word.lower().strip()
            if not w:
                continue
            if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text):
                if best is None or len(w) > best[0]:
                    best = (len(w), p.id)
    return best[1] if best else None


class FallbackRouter:
    name = "fallback:keywords"

    async def route(self, message: str, projects: list[ProjectConfig], *, has_image: bool = False,
                    history: list[tuple[str, str]] | None = None,
                    current_project: str | None = None) -> RouterDecision:
        project = match_project(message, projects)
        if project is None and current_project and any(p.id == current_project for p in projects):
            if _CODING.search(message):
                project = current_project  # sticky: a coding request inside a project chat is about that project
        skills: list[str] = []
        if project:
            skills = next((p.skills for p in projects if p.id == project), [])

        def d(intent: str, **kw) -> RouterDecision:
            return RouterDecision(project=project, intent=intent, decided_by="fallback", skills=skills, **kw)

        if has_image:
            return d("image_question", agent="external", confidence=0.9, reason="message has an image")
        if _USAGE.search(message):
            return d("usage_query", agent="system", confidence=0.7, reason="mentions usage/tokens/limits")
        if _COMMAND.search(message) and re.search(r"\bagent-[0-9a-f]+\b", message):
            return d("command", agent="system", confidence=0.7, reason="imperative on an agent id")
        if project and _CODING.search(message):
            title = message.strip().splitlines()[0][:80]
            return d(
                "coding_task", agent="codex", requires_coding_agent=True, task_title=title,
                confidence=0.6, reason=f"coding verb + project '{project}'",
            )
        if _SYSTEM.search(message):
            return d("system_query", agent="system", confidence=0.6, reason="asks about agents/tasks/status")
        if project:
            return d("simple_question", agent="local", confidence=0.5, reason=f"mentions project '{project}'")
        return d("general_question", agent="external", confidence=0.4, reason="no project or system keywords")


# ---------------- answerer ----------------

@dataclass
class FallbackAnswer:
    text: str
    provider: str = "fallback"
    handoff_url: str | None = None
    usage: UsageRecord | None = None


class FallbackAnswerer:
    name = "fallback:unavailable"

    async def answer(
        self,
        message: str,
        decision: RouterDecision,
        *,
        context: str = "",
        attachments: list[ChatAttachment] | None = None,
    ) -> FallbackAnswer:
        if decision.intent == "image_question" or attachments:
            return FallbackAnswer(
                text=(
                    "I can't look at images right now — the model router (`tanayos_router`) isn't loaded, "
                    "so neither Gemini vision nor the local vision model is available. "
                    "You can ask ChatGPT instead."
                ),
                handoff_url="https://chatgpt.com/",
            )
        return FallbackAnswer(
            text=(
                "The local model is unavailable — the model router (`tanayos_router`) isn't loaded, so I can't "
                "answer free-form questions yet. Deterministic commands still work: try `/status`, `/projects`, "
                "`/agents`, `/usage`, `/models` or `/start <project> <prompt>`."
            )
        )

    async def models(self) -> list[ModelInfo]:
        return []


# ---------------- agent manager ----------------

class FallbackAgentManager:
    name = "fallback:no-agents"

    def __init__(self, message: str | None = None) -> None:
        self._msg = message or "Agent manager unavailable: `tanayos_agents` is not installed or failed to load."

    async def start(self, *, project: ProjectConfig, prompt: str, task_id: str | None = None,
                    skill_context: str = "", use_worktree: bool = True, workspace_note: str = "") -> Agent:
        raise AgentManagerUnavailable(self._msg)

    async def stop(self, agent_id: str) -> Agent:
        raise AgentManagerUnavailable(self._msg)

    async def restart(self, agent_id: str) -> Agent:
        raise AgentManagerUnavailable(self._msg)

    async def send_input(self, agent_id: str, text: str) -> None:
        raise AgentManagerUnavailable(self._msg)

    def get(self, agent_id: str) -> Agent | None:
        return None

    def list(self) -> list[Agent]:
        return []

    def output(self, agent_id: str, since: int = 0) -> list[str]:
        return []

    async def diff(self, agent_id: str) -> str:
        raise AgentManagerUnavailable(self._msg)


# ---------------- claude usage monitor ----------------

class FallbackUsageMonitor:
    name = "fallback:no-usage"

    def __init__(self, limit_5h: int, limit_7d: int) -> None:
        self.limit_5h = limit_5h
        self.limit_7d = limit_7d

    async def snapshot(self) -> ClaudeUsageSnapshot:
        def w(window: str, limit: int) -> ClaudeUsageWindow:
            return ClaudeUsageWindow(
                window=window, input_tokens=0, output_tokens=0, cache_read_tokens=0, cache_creation_tokens=0,
                messages=0, weighted_tokens=0, limit=limit, percent=0.0, level="ok",
            )
        return ClaudeUsageSnapshot(windows=[w("5h", self.limit_5h), w("7d", self.limit_7d)])

    async def run(self, bus: EventBus, interval_s: float = 60.0) -> None:
        while True:
            await asyncio.sleep(3600)
