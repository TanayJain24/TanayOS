"""Service interfaces. The orchestrator owns the HTTP/WebSocket server and wires these together
in-process. model-router and agent-manager are Python libraries implementing these protocols."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from .models import (
    Agent,
    ChatAttachment,
    ClaudeUsageSnapshot,
    Event,
    ModelInfo,
    ProjectConfig,
    RouterDecision,
    UsageRecord,
)


# ---------- Event bus ----------

EventHandler = Callable[[Event], Awaitable[None]]


class EventBus:
    """Tiny in-process pub/sub. publish() never blocks on slow subscribers."""

    def __init__(self) -> None:
        self._handlers: list[EventHandler] = []

    def subscribe(self, handler: EventHandler) -> Callable[[], None]:
        self._handlers.append(handler)
        return lambda: self._handlers.remove(handler)

    async def publish(self, event: Event) -> None:
        for h in list(self._handlers):
            asyncio.create_task(_safe(h, event))


async def _safe(h: EventHandler, e: Event) -> None:
    try:
        await h(e)
    except Exception as exc:  # a broken subscriber must never break publishers
        print(f"[eventbus] handler error on {e.type}: {exc!r}")


# ---------- Model providers (services/model-router) ----------

class LocalModelProvider(Protocol):
    name: str  # e.g. "ollama:qwen3:8b"

    async def generate(self, prompt: str, system: str | None = None, *, images: list[ChatAttachment] | None = None) -> str: ...
    def stream(self, prompt: str, system: str | None = None) -> AsyncIterator[str]: ...
    async def classify(self, prompt: str, schema: dict, system: str | None = None) -> dict: ...
    async def embed(self, text: str) -> list[float]: ...
    async def health(self) -> bool: ...


class Router(Protocol):
    async def route(self, message: str, projects: list[ProjectConfig], *, has_image: bool = False) -> RouterDecision: ...


class Answerer(Protocol):
    """Answers non-coding questions. Picks provider by intent:
    simple_question -> local; general_question -> gemini then local;
    image_question -> gemini vision then local vision then ChatGPT handoff."""

    async def answer(
        self,
        message: str,
        decision: RouterDecision,
        *,
        context: str = "",
        attachments: list[ChatAttachment] | None = None,
    ) -> "AnswerResult": ...

    async def models(self) -> list[ModelInfo]: ...


class AnswerResult(Protocol):
    text: str
    provider: str
    handoff_url: str | None
    usage: UsageRecord | None


# ---------- Agent manager (services/agent-manager) ----------

class AgentManager(Protocol):
    async def start(
        self,
        *,
        project: ProjectConfig,
        prompt: str,
        task_id: str | None = None,
        skill_context: str = "",
        use_worktree: bool = True,
        workspace_note: str = "",  # extra Workspace instructions (ship workflow: todos, subagents, ship-report)
    ) -> Agent: ...

    async def stop(self, agent_id: str) -> Agent: ...
    async def restart(self, agent_id: str) -> Agent: ...
    async def send_input(self, agent_id: str, text: str) -> None: ...
    def get(self, agent_id: str) -> Agent | None: ...
    def list(self) -> list[Agent]: ...
    def output(self, agent_id: str, since: int = 0) -> list[str]: ...  # buffered terminal chunks
    async def diff(self, agent_id: str) -> str: ...


class ClaudeUsageMonitor(Protocol):
    async def snapshot(self) -> ClaudeUsageSnapshot: ...
    async def run(self, bus: EventBus, interval_s: float = 60.0) -> None: ...  # emits usage.claude / usage.warning
