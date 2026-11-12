"""Chat flow per docs/CONTRACTS.md:
1. slash commands (deterministic) 2. router.route() 3. dispatch by intent 4. persist + publish chat.message.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from tanayos_core.models import (
    Agent,
    ChatMessage,
    ChatMove,
    ChatRequest,
    ChatSuggestMove,
    Event,
    Project,
    ProjectConfig,
    RouterDecision,
    Task,
    now,
)

from . import fallbacks
from .db import CANONICAL_PREFIX, GENERAL_TOPIC, canonical_chat_id, start_of_today_utc
from .state import Orchestrator

try:  # the router package owns the phrasing rules; keep chat working if it's unavailable
    from tanayos_router.rules import is_site_action
except ImportError:  # pragma: no cover
    def is_site_action(text: str) -> bool:
        return bool(re.search(r"\b(localhost|site|dev\s*server)\b", text)) and bool(
            re.search(r"\b(down|not working|isnt working|refresh|restart|start)\b", text))

log = logging.getLogger("tanayos.chat")

try:  # deterministic follow-up / change-request rules live with the router; optional like the router itself
    from tanayos_router import rules as _rules
except ImportError:  # pragma: no cover
    _rules = None

HISTORY_LOAD = 10  # recent messages loaded for follow-up resolution (the LLM router gets ROUTER_HISTORY_MESSAGES of them)
PLAN_HEADER = "## Plan discussed in chat (use as guidance, verify against the real code)"
PLAN_MAX_CHARS = 4000
_ACTIVE = ("QUEUED", "STARTING", "RUNNING", "WAITING")

HELP = """**Commands**
- `/projects` — projects with git + activity
- `/agents` — agents (active first)
- `/status` — overview: agents, open tasks, model usage
- `/start <project> <prompt>` — run the free stack or Codex on a project (`#codex` forces Codex)
- `/stop <agent-id>` — stop an agent
- `/usage` — model usage today
- `/models` — available models and today's counts
- `/paper <pdf link>` — summarize a research paper with Gemini and save it to your library (`/papers` lists them)"""

SLASH = re.compile(r"^\s*/(\w+)\b\s*(.*)$", re.S)

# Placement (docs/CONTRACTS.md "Topic chats"): only *clear* other-project messages are filed elsewhere.
MOVE_RULES_CONFIDENCE = 0.85
MOVE_LLM_CONFIDENCE = 0.8


@dataclass
class Placement:
    conversation_id: str  # where the exchange is saved
    moved: ChatMove | None = None
    suggest_move: ChatSuggestMove | None = None
    created: bool = False  # destination chat was created for this message


# ---------------------------------------------------------------- one chat per topic

def topic_exists(orch: Orchestrator, topic: str) -> bool:
    return topic == GENERAL_TOPIC or orch.project_config(topic) is not None or orch.db.custom_topic(topic) is not None


def resolve_chat(orch: Orchestrator, conversation_id: str | None, *, fallback_general: bool = False) -> str | None:
    """The chat a client's conversation id means now (docs/CONTRACTS.md "One chat per topic"): ids merged away by
    the migration -> their topic's canonical chat; `chat-<topic>` of an existing topic -> that chat (created on
    demand); "default" -> chat-general (unless it still holds messages). Unknown -> None, or chat-general when
    `fallback_general` (POST /chat never creates a stray second chat)."""
    db = orch.db
    cid = db.resolve_conversation(conversation_id)
    if cid is not None and db.one("SELECT 1 FROM conversations WHERE id=?", (cid,)) is not None:
        return cid
    raw = cid or (conversation_id or "").strip()  # an alias whose chat isn't there (yet) -> create it on demand
    if raw.startswith(CANONICAL_PREFIX):
        topic = raw[len(CANONICAL_PREFIX):]
        if topic and topic_exists(orch, topic):
            return db.ensure_topic_chat(topic)
    return db.ensure_topic_chat(GENERAL_TOPIC) if fallback_general else None


# ---------------------------------------------------------------- formatting

def _ago(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    s = int((now() - dt).total_seconds())
    if s < 60:
        return f"{max(s, 0)}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _git_str(p: Project) -> str:
    g = p.git
    if g is None or not g.is_repo:
        return "not a git repo"
    bits = [f"`{g.branch or '?'}`"]
    bits.append(f"{g.changed_files} changed" if g.changed_files else "clean")
    if g.ahead or g.behind:
        bits.append(f"↑{g.ahead} ↓{g.behind}")
    return ", ".join(bits)


def fmt_projects(projects: list[Project]) -> str:
    if not projects:
        return "No projects configured. Add one in `projects/<id>.yaml`."
    lines = ["**Projects**", "", "| Project | Status | Git | Agents | Open tasks | Last activity |",
             "|---|---|---|---|---|---|"]
    for p in projects:
        lines.append(
            f"| **{p.name}** (`{p.id}`) | {p.status.value} | {_git_str(p)} | {p.active_agents} | "
            f"{p.active_tasks} | {_ago(p.last_activity)} |"
        )
    return "\n".join(lines)


def fmt_agents(agents: list[Agent], available: bool = True) -> str:
    if not agents:
        msg = "No agents yet."
        if not available:
            msg += " (Agent manager is not loaded, so agents can't be started right now.)"
        return msg
    lines = ["**Agents**", "", "| Agent | Project | Status | Task | Started |", "|---|---|---|---|---|"]
    for a in agents[:30]:
        task = (a.task or "").replace("\n", " ").replace("|", "\\|")
        if len(task) > 60:
            task = task[:57] + "..."
        lines.append(f"| `{a.id}` | {a.project_id or '—'} | {a.status.value} | {task or '—'} | {_ago(a.started_at)} |")
    return "\n".join(lines)


def fmt_tasks(tasks: list[Task]) -> str:
    if not tasks:
        return "No open tasks."
    lines = ["| Task | Project | Status | Agent |", "|---|---|---|---|"]
    for t in tasks[:20]:
        lines.append(f"| {t.title} (`{t.id}`) | {t.project_id or '—'} | {t.status.value} | {t.assigned_agent or '—'} |")
    return "\n".join(lines)


def fmt_number(n: int | float) -> str:
    n = float(n)
    for unit, div in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(n) >= div:
            return f"{n / div:.1f}{unit}"
    return f"{int(n)}"


async def fmt_usage(orch: Orchestrator) -> str:
    snap = await orch.claude_snapshot()
    lines = ["**Model usage**", ""]
    if snap.windows:
        lines += ["| Window | Weighted tokens | Limit | % | Level | Messages | Resets |", "|---|---|---|---|---|---|---|"]
        for w in snap.windows:
            resets = w.resets_at.strftime("%Y-%m-%d %H:%M UTC") if w.resets_at else "—"
            lines.append(
                f"| {w.window} | {fmt_number(w.weighted_tokens)} | {fmt_number(w.limit)} | {w.percent:.0f}% | "
                f"{w.level} | {w.messages} | {resets} |"
            )
    else:
        lines.append("No usage windows available.")
    if snap.active_sessions:
        lines.append(f"\nActive coding sessions: {snap.active_sessions}")
    if snap.by_project:
        # Known projects by name; any other folder (keys are raw cwd paths) is summed into "other".
        names = {c.id: c.name for c in orch.project_configs()}
        grouped: dict[str, int] = {}
        for k, v in snap.by_project.items():
            label = names.get(k, "other")
            grouped[label] = grouped.get(label, 0) + v
        top = sorted(grouped.items(), key=lambda kv: kv[1], reverse=True)[:6]
        lines.append("\n5h by project: " + ", ".join(f"{k} {fmt_number(v)}" for k, v in top))
    if orch.components.get("usage_monitor") == "fallback":
        lines.append("\n_Usage monitor not loaded (`tanayos_agents` missing) — numbers are empty._")

    records = orch.db.usage_since(start_of_today_utc())
    lines += ["", "**Model usage today**"]
    if not records:
        lines.append("No model requests recorded today.")
    else:
        agg: dict[str, list[int]] = {}
        for r in records:
            k = f"{r.provider}:{r.model}"
            a = agg.setdefault(k, [0, 0, 0])
            a[0] += 1
            a[1] += r.input_tokens
            a[2] += r.output_tokens
        lines += ["| Model | Requests | In | Out |", "|---|---|---|---|"]
        for k, (n, i, o) in sorted(agg.items(), key=lambda kv: -kv[1][0]):
            lines.append(f"| {k} | {n} | {fmt_number(i)} | {fmt_number(o)} |")
    return "\n".join(lines)


async def fmt_models(orch: Orchestrator) -> str:
    from .app_helpers import merged_models  # local import to avoid cycle

    models = await merged_models(orch)
    if not models:
        return "No models reported." + (
            " (Model router not loaded.)" if orch.components.get("answerer") == "fallback" else ""
        )
    lines = ["**Models**", "", "| Model | Available | Loaded | Requests today | Tokens today | Quota |",
             "|---|---|---|---|---|---|"]
    for m in models:
        quota = f"{m.quota_used_today or 0}/{m.quota_limit}" if m.quota_limit else "—"
        lines.append(
            f"| {m.provider}:{m.name} | {'yes' if m.available else 'no'} | {'yes' if m.loaded else 'no'} | "
            f"{m.requests_today} | {fmt_number(m.tokens_today)} | {quota} |"
        )
    return "\n".join(lines)


async def fmt_status(orch: Orchestrator, project_id: str | None = None) -> str:
    if project_id:
        p = await orch.get_project(project_id)
        if p:
            agents = orch.list_agents(project_id=project_id)
            tasks = orch.db.list_tasks(project_id=project_id, status="TODO,IN_PROGRESS,BLOCKED,WAITING")
            active = [a for a in agents if a.status.value in ("QUEUED", "STARTING", "RUNNING", "WAITING")]
            out = [
                f"**{p.name}** — {p.status.value}",
                f"- Path: `{p.path}`",
                f"- Git: {_git_str(p)}" + (f" — last commit: _{p.git.last_commit}_" if p.git and p.git.last_commit else ""),
                f"- Active agents: {len(active)} · Open tasks: {len(tasks)} · Last activity: {_ago(p.last_activity)}",
            ]
            if active:
                out += ["", fmt_agents(active, orch.agents_available)]
            if tasks:
                out += ["", "**Open tasks**", "", fmt_tasks(tasks)]
            return "\n".join(out)

    projects = await orch.build_projects()
    active = orch.list_agents(active=True)
    tasks = orch.db.list_tasks(status="TODO,IN_PROGRESS,BLOCKED,WAITING")
    snap = await orch.claude_snapshot()
    usage = ", ".join(f"{w.window}: {w.percent:.0f}% ({w.level})" for w in snap.windows) or "n/a"
    out = [
        "**Status**",
        f"- Projects: {len(projects)} ({sum(1 for p in projects if p.status.value == 'ACTIVE')} active)",
        f"- Running agents: {len(active)}",
        f"- Open tasks: {len(tasks)}",
        f"- Model usage: {usage}",
    ]
    if active:
        out += ["", fmt_agents(active, orch.agents_available)]
    if tasks:
        out += ["", "**Open tasks**", "", fmt_tasks(tasks)]
    return "\n".join(out)


def project_summary(orch: Orchestrator, decision: RouterDecision) -> str:
    """Short context string for the answerer."""
    cfgs = orch.project_configs()
    if decision.project:
        cfg = next((c for c in cfgs if c.id == decision.project), None)
        if cfg:
            row = orch.db.project_row(cfg.id)
            tasks = orch.db.list_tasks(project_id=cfg.id, status="TODO,IN_PROGRESS,BLOCKED,WAITING", limit=5)
            agents = orch.list_agents(project_id=cfg.id, active=True)
            git = orch.git._cache.get(cfg.path)
            g = git[1] if git else None
            lines = [
                f"Project: {cfg.name} (id {cfg.id}) — {row['description'] if row else cfg.description}",
                f"Path: {cfg.path}",
            ]
            if g and g.is_repo:
                lines.append(f"Git: branch {g.branch}, {g.changed_files} changed files, last commit: {g.last_commit}")
            if cfg.staging_url:
                lines.append(f"Staging: {cfg.staging_url}")
            lines.append(f"Active agents: {len(agents)}; open tasks: " + ("; ".join(t.title for t in tasks) or "none"))
            # The project's own skill notes (what it is, stack, layout) so the local model doesn't guess basics.
            notes = orch.skill_context([s for s in cfg.skills if s != "git"])[:2500]
            if notes:
                lines.append("Project notes (authoritative; if the answer isn't here or above, say you're not sure):\n" + notes)
            return "\n".join(lines)
    return "Projects: " + "; ".join(f"{c.name} ({c.id}): {c.description}" for c in cfgs)


def _with_integration_context(orch: Orchestrator, base: str, decision: RouterDecision, req: ChatRequest) -> str:
    """Append plug-in context (memory, class directions, …) for the local answerer."""
    from . import integrations
    topic = orch.db.conversation_topic(req.conversation_id) if hasattr(orch.db, "conversation_topic") else None
    extra = integrations.context_for(orch, project=decision.project, topic=topic, message=req.message)
    return f"{base}\n\n{extra}" if extra else base


_TITLE_POLITE = re.compile(
    r"^\s*(?:(?:hey|hi|hello|ok|okay|yo|so|alright)\b[\s,!.]*)?"
    r"(?:(?:please|pls|plz|kindly|can you|could you|would you|will you|can u|could u|would u|"
    r"i need you to|i want you to|i'd like you to|go ahead and|quickly|just)\b[\s,]*)*",
    re.IGNORECASE,
)


def conversation_title(message: str, max_words: int = 6, max_len: int = 48) -> str:
    """Deterministic chat title from the first user message: "can you fix the login bug in pantheon?" ->
    "Fix the login bug in pantheon"."""
    t = (message or "").replace("’", "'").strip()
    t = next((ln for ln in t.splitlines() if ln.strip()), "")
    t = re.sub(r"^/(\w+)\s*", lambda m: m.group(1) + " ", t)  # "/start x fix" -> "start x fix"
    t = _TITLE_POLITE.sub("", t, count=1)
    t = re.sub(r"\s+", " ", t).strip()
    words = t.split(" ")
    t = " ".join(words[:max_words])
    if len(t) > max_len:
        t = t[:max_len].rsplit(" ", 1)[0] or t[:max_len]
    t = t.strip(" .,!?;:-—'\"")
    if not t:
        return "New chat"
    return t[:1].upper() + t[1:]


# ---------------------------------------------------------------- handlers

_REFERS_BACK = re.compile(
    r"\b(the\s+same|same\s+(thing|for|on|as)|also|too|as\s+well|again|that|this|those|these|it|them|another|other\s+(one|page))\b",
    re.I)


class ChatService:
    def __init__(self, orch: Orchestrator) -> None:
        self.orch = orch

    def _reply(self, req: ChatRequest, content: str, **kw) -> ChatMessage:
        kw.setdefault("provider", "system")
        return ChatMessage(conversation_id=req.conversation_id, role="assistant", content=content, **kw)

    async def handle(self, req: ChatRequest) -> ChatMessage:
        try:  # old clients may still send a conversation id the one-chat migration merged away
            resolved = resolve_chat(self.orch, req.conversation_id, fallback_general=True)
        except Exception as exc:
            log.error("could not resolve conversation %r: %r", req.conversation_id, exc)
            resolved = None
        if resolved and resolved != req.conversation_id:
            req = req.model_copy(update={"conversation_id": resolved})
        topic = self._topic(req.conversation_id)
        user = ChatMessage(conversation_id=req.conversation_id, role="user", content=req.message)
        place: Placement | None = None
        try:
            reply, decision, place = await self._dispatch(req, topic)
        except Exception as exc:
            log.exception("chat failed")
            reply, decision = self._reply(req, f"Something went wrong handling that: `{exc!r}`"), None
        place = place or Placement(req.conversation_id)
        dest = place.conversation_id
        user.conversation_id = dest
        reply.conversation_id = dest
        reply.moved = place.moved
        reply.suggest_move = place.suggest_move
        if decision is not None:
            user.route = decision
        try:
            if req.message.strip() and not self.orch.db.chat_history(dest, limit=1):
                self.orch.db.auto_title_conversation(dest, conversation_title(req.message))
        except Exception as exc:
            log.error("could not title conversation: %r", exc)
        self.orch.db.save_chat(user)
        self.orch.db.save_chat(reply)
        for m in (user, reply):
            await self.orch.bus.publish(
                Event(
                    type="chat.message", agent_id=m.agent_id,
                    project_id=(decision.project if decision else None),
                    data=m.model_dump(mode="json"),
                )
            )
        await self._update_attention(decision, reply)
        return reply

    # ---- topics / placement
    def _topic(self, conversation_id: str) -> str:
        try:
            return self.orch.db.conversation_topic(conversation_id)
        except Exception as exc:
            log.error("could not read conversation topic: %r", exc)
            return GENERAL_TOPIC

    def _topic_project(self, topic: str) -> ProjectConfig | None:
        return self.orch.project_config(topic) if topic and topic != GENERAL_TOPIC else None

    def _place(self, req: ChatRequest, topic: str, decision: RouterDecision,
               projects: list[ProjectConfig]) -> Placement:
        """Move only when the message clearly belongs to another project's topic; otherwise stay (and suggest a
        move when the local model picked another project). General questions in a project chat stay."""
        cur = req.conversation_id
        cls_place = self._place_class(cur, topic, decision)
        if cls_place is not None:
            return cls_place
        target = decision.project
        cfg = self.orch.project_config(target) if target else None
        if cfg is None or target == topic or canonical_chat_id(target) == cur:
            return Placement(cur)
        named = None
        appears = False
        if _rules is not None:
            named = _rules.mentioned_project(req.message, projects, self._topic_project(topic))
            appears = any(m.project.id == target for m in _rules.match_projects(req.message, projects))
        explicit = named is not None and named.id == target
        by = decision.decided_by
        clear = explicit or (by == "rules" and decision.confidence >= MOVE_RULES_CONFIDENCE) \
            or (by == "llm" and decision.confidence >= MOVE_LLM_CONFIDENCE and appears)
        db = self.orch.db
        if not clear:
            if by == "llm":
                return Placement(cur, suggest_move=ChatSuggestMove(
                    topic=target, conversation_id=canonical_chat_id(target), label=f"Move to {cfg.name}"))
            return Placement(cur)
        canon = canonical_chat_id(target)
        created = db.get_conversation(canon) is None
        dest = db.ensure_topic_chat(target, cfg.name)  # the target topic's one chat
        reason = f"mentions {cfg.name}" if explicit else (decision.reason or f"about {cfg.name}")
        return Placement(dest, created=created, moved=ChatMove(
            from_conversation_id=cur, to_conversation_id=dest, topic=target, reason=reason,
            confidence=decision.confidence))

    def _place_class(self, cur: str, topic: str, decision: RouterDecision) -> Placement | None:
        """Class subtopics (docs/CONTRACTS.md "Classes"): a decision about a class (`tools` "class:<id>", set by the
        router's class rules when the message names the course) is filed into that class's one chat — same `moved`
        / Undo flow as projects. Inside the class chat itself it stays."""
        cls = _rules.class_of(decision) if _rules is not None and hasattr(_rules, "class_of") else None
        if not cls:
            return None
        if cls == topic or canonical_chat_id(cls) == cur or not topic_exists(self.orch, cls):
            return Placement(cur)
        db = self.orch.db
        canon = canonical_chat_id(cls)
        created = db.get_conversation(canon) is None
        title = db.topic_title(cls)
        dest = db.ensure_topic_chat(cls, title)
        return Placement(dest, created=created, moved=ChatMove(
            from_conversation_id=cur, to_conversation_id=dest, topic=cls,
            reason=f"mentions {title.split(' · ')[0]}", confidence=decision.confidence))

    def _current_class(self, topic: str) -> str | None:
        """The class whose chat this is (sticky context like a project chat), else None."""
        if not topic or not topic.startswith("class-"):
            return None
        try:
            row = self.orch.db.topic_row(topic)
        except Exception:
            return None
        return topic if row is not None and row["kind"] == "class" else None

    def _class_refs(self) -> list:
        try:
            from .integrations.classes_store import class_refs
            return class_refs(self.orch)
        except Exception as exc:
            log.error("could not load classes for routing: %r", exc)
            return []

    async def _update_attention(self, decision: RouterDecision | None, reply: ChatMessage) -> None:
        """A message routed to a project answers Claude's open questions there; then re-push attention
        (a new suggested_command glows "Confirm start", a clicked one stops glowing)."""
        orch = self.orch
        try:
            answering = decision is not None and decision.project and decision.intent not in ("system_query", "usage_query")
            pids = {decision.project} if answering else set()
            launched = self._agent_project(reply.agent_id)
            if launched:
                pids.add(launched)
            for pid in pids:
                cfg = orch.project_config(pid)
                if cfg is not None:
                    await orch.ship.clear_questions(cfg)
            await orch.attention.refresh()
        except Exception as exc:
            log.error("attention update failed: %r", exc)

    async def _dispatch(
        self, req: ChatRequest, topic: str = GENERAL_TOPIC
    ) -> tuple[ChatMessage, RouterDecision | None, Placement | None]:
        m = SLASH.match(req.message)
        if m:
            return await self.slash(req, m.group(1).lower(), m.group(2).strip()), None, None

        orch = self.orch
        projects = orch.project_configs()
        has_image = bool(req.attachments)
        history = self._recent(req.conversation_id)
        current = self._topic_project(topic)  # the chat's project: the default for messages naming none
        current_class = self._current_class(topic)  # or the chat's class (classes are subtopics, not projects)

        # "yes" / "implement that" / "no no that's for tanayos": resolve against the previous request
        # (follow-ups always stay in the current conversation)
        if not has_image:
            try:
                handled = await self._followup(req, projects, history, current)
            except Exception:
                log.exception("follow-up resolution failed; routing normally")
                handled = None
            if handled is not None:
                return handled[0], handled[1], None

        try:
            decision = await self._route(req.message, projects, has_image, history, current, current_class)
        except Exception as exc:
            log.error("router failed (%r); using keyword fallback", exc)
            decision = await fallbacks.FallbackRouter().route(
                req.message, projects, has_image=has_image, current_project=current.id if current else None)
            decision.reason = f"router error, keyword fallback: {decision.reason}"
        if has_image and decision.intent != "image_question":
            decision.intent = "image_question"
        elif _rules is not None:
            # never answer a change request about a project with a local-model "plan"
            try:
                decision = _rules.enforce_change_requests(decision, req.message, projects, current)
            except TypeError:  # older rules module
                decision = _rules.enforce_change_requests(decision, req.message, projects)

        place = self._place(req, topic, decision, projects)
        if place.moved is not None:  # handlers (task origins, agent summaries) work in the destination chat
            req = req.model_copy(update={"conversation_id": place.conversation_id})
        reply, decision = await self._handle_intent(req, decision)
        return reply, decision, place

    async def _handle_intent(self, req: ChatRequest, decision: RouterDecision) -> tuple[ChatMessage, RouterDecision]:
        orch = self.orch
        intent = decision.intent
        if intent != "usage_query":
            # integrations (calendar, todoist, email, deadlines, memory, classes…) may claim the message
            from . import integrations
            claimed = await integrations.handle_chat(orch, req, decision)
            if claimed is not None:
                return claimed, decision
        if intent == "system_query":
            return self._reply(req, await fmt_status(orch, decision.project), route=decision), decision
        if intent == "usage_query":
            return self._reply(req, await fmt_usage(orch), route=decision), decision
        if intent == "coding_task":
            return await self.coding_task(req, decision), decision
        if intent == "command":
            handled = await self.command(req, decision)
            if handled is not None:
                return handled, decision
        return await self.answer(req, decision), decision

    # ---- history / follow-ups
    def _recent(self, conversation_id: str) -> list[ChatMessage]:
        try:
            # gmail digests carry untrusted sender/subject text: never feed them to the router
            return [m for m in self.orch.db.chat_history(conversation_id, limit=HISTORY_LOAD)
                    if m.role in ("user", "assistant") and m.provider != "gmail"]
        except Exception as exc:
            log.error("could not load chat history: %r", exc)
            return []

    async def _route(self, message: str, projects: list[ProjectConfig], has_image: bool,
                     history: list[ChatMessage], current: ProjectConfig | None = None,
                     current_class: str | None = None) -> RouterDecision:
        router = self.orch.router
        try:
            params = inspect.signature(router.route).parameters
        except (TypeError, ValueError):
            params = {}
        kw: dict = {}
        classes = self._class_refs()
        if classes:
            if "classes" in params:
                kw["classes"] = classes
                kw["current_class"] = current_class
            elif _rules is not None and hasattr(_rules, "route_class"):  # a router without class support
                d = _rules.route_class(message, projects, classes, current_class=current_class, has_image=has_image)
                if d is not None:
                    return d
        if "history" in params and history:
            kw["history"] = [(m.role, m.content) for m in history]
        if "current_project" in params and current is not None:
            kw["current_project"] = current.id
        return await router.route(message, projects, has_image=has_image, **kw)

    def _agent_project(self, agent_id: str | None) -> str | None:
        if not agent_id:
            return None
        try:
            a = self.orch.get_agent(agent_id)
        except Exception:
            a = None
        return a.project_id if a else None

    def _agent_active(self, agent_id: str | None) -> bool:
        try:
            a = self.orch.get_agent(agent_id)
        except Exception:
            return False
        return a is not None and a.status.value in _ACTIVE

    def _open_task_for(self, cfg: ProjectConfig, request: str) -> Task | None:
        want = request.strip()
        if not want:
            return None
        for t in self.orch.db.list_tasks(project_id=cfg.id, status="TODO,IN_PROGRESS,BLOCKED,WAITING", limit=50):
            if (t.description or "").strip().startswith(want):
                return t
        return None

    async def _followup(
        self, req: ChatRequest, projects: list[ProjectConfig], history: list[ChatMessage],
        current: ProjectConfig | None = None,
    ) -> tuple[ChatMessage, RouterDecision] | None:
        """Deterministic follow-ups. Returns None to route the message normally."""
        if _rules is None or not history:
            return None
        fu = _rules.detect_followup(req.message, projects)
        if fu is None:
            return None

        # most recent substantive user request (not a slash command, not itself a follow-up)
        prev_i: int | None = None
        for i in range(len(history) - 1, -1, -1):
            m = history[i]
            if m.role != "user" or m.content.lstrip().startswith("/"):
                continue
            if _rules.detect_followup(m.content, projects) is not None:
                continue
            prev_i = i
            break
        if prev_i is not None and fu.kind in ("affirm", "action") and fu.project is None:
            # "yes do it" after an aside ("what's the capital of france"): answer the request before the aside
            r = history[prev_i].route
            if r is not None and r.intent == "general_question" and r.project is None:
                for i in range(prev_i - 1, -1, -1):
                    m = history[i]
                    if m.role != "user" or m.content.lstrip().startswith("/") \
                            or _rules.detect_followup(m.content, projects) is not None:
                        continue
                    if m.route is not None and m.route.intent == "general_question" and m.route.project is None:
                        continue
                    prev_i = i
                    break
        prev = history[prev_i] if prev_i is not None else None
        after = history[prev_i + 1:] if prev_i is not None else history
        replies = [m for m in after if m.role == "assistant"]

        # the button the user is answering: latest suggestion not superseded by a launch
        sugg: ChatMessage | None = None
        for m in reversed(replies):
            if m.agent_id:
                break
            if m.suggested_command:
                sugg = m
                break
        sugg_pid = None
        if sugg is not None:
            sm = re.match(r"^\s*/start\s+(\S+)", sugg.suggested_command or "")
            sp = self.orch.resolve_project(sm.group(1)) if sm else None
            sugg_pid = sp.id if sp else None

        prev_route = prev.route if prev is not None else None
        prev_pid = prev_route.project if prev_route else None
        if prev is not None and prev_pid is None:
            bp = _rules.best_project(prev.content, projects)
            prev_pid = bp.id if bp else None
        if prev is not None and prev_pid is None and current is not None \
                and prev_route is not None and prev_route.intent != "general_question":
            prev_pid = current.id  # the previous request was about this chat's project
        launched_pid = next((self._agent_project(m.agent_id) for m in reversed(replies) if m.agent_id), None)

        pid = (fu.project.id if fu.project else None) or prev_pid or sugg_pid or launched_pid \
            or (current.id if current else None)
        cfg = self.orch.project_config(pid) if pid else None
        if cfg is None:
            return None  # nothing to resolve against; the LLM router (with history) gets it

        # 1. a pending "Start Claude on X" button for the same project -> same as clicking it
        if sugg is not None and fu.kind != "same_for" and (fu.project is None or sugg_pid in (None, cfg.id)):
            sm = SLASH.match(sugg.suggested_command or "")
            if sm and sm.group(1).lower() == "start":
                parts = sm.group(2).strip().split(None, 1)
                scfg = self.orch.resolve_project(parts[0]) if parts else None
                if scfg is not None and len(parts) == 2:
                    d = _rules.make_decision(
                        "coding_task", project=scfg, message=parts[1], confidence=0.95, decided_by="rules",
                        reason="follow-up: ran the suggested command",
                    )
                    return await self._launch(req, scfg, parts[1], d.task_title, d.skills or scfg.skills, d), d
            elif sm:
                return await self.slash(req, sm.group(1).lower(), sm.group(2).strip()), None

        if prev is None:
            return None
        if prev_route is not None and prev_route.intent in ("system_query", "usage_query", "command"):
            return None  # "yes" after a status question isn't a coding request
        if fu.kind == "affirm":
            change_like = (prev_route is not None and prev_route.intent in ("coding_task", "file_organization")) \
                or _rules.is_change_request(prev.content, code_nouns=True)
            if not change_like:
                return None

        # 2. already running / queued for this request + project -> don't start a duplicate
        dup = self._open_task_for(cfg, prev.content)
        if dup is not None:
            d = _rules.make_decision("coding_task", project=cfg, message=prev.content, confidence=0.9,
                                     decided_by="rules", reason="follow-up to previous request (already started)")
            state = "in progress" if dup.status.value == "IN_PROGRESS" else dup.status.value.lower().replace("_", " ")
            agent = f", agent `{dup.assigned_agent}`" if dup.assigned_agent else ""
            return self._reply(
                req, f"Already on it: task **{dup.title}** (`{dup.id}`{agent}) on **{cfg.name}** is {state}. "
                     "Follow it in the terminal panel.",
                route=d, agent_id=dup.assigned_agent,
            ), d

        # 3. start Claude on the previous request (+ the plan the local model wrote, + this message)
        plan = None
        for m in reversed(replies):
            r = m.route
            local = (r is not None and r.agent == "local") or (m.provider or "").startswith("ollama")
            if local and r is not None and r.project == cfg.id and m.content.strip() \
                    and not (m.provider or "").startswith(("system", "error")):
                plan = m.content.strip()
                break
        prompt = prev.content.strip()
        if plan:
            if len(plan) > PLAN_MAX_CHARS:
                plan = plan[:PLAN_MAX_CHARS].rstrip() + "\n…"
            prompt += f"\n\n{PLAN_HEADER}\n{plan}"
        prompt += f"\n\nFollow-up from user: {req.message.strip()}"
        title_cfg = self.orch.project_config(prev_pid) if prev_pid else cfg
        d = _rules.make_decision(
            "coding_task", project=cfg, message=prev.content + "\n" + req.message, confidence=0.9,
            decided_by="rules", reason="follow-up to previous request",
            task_title=_rules.clean_title(prev.content, title_cfg),
        )
        reply = await self.coding_task(req, d, prompt=prompt)
        if fu.kind == "correction":
            wrong = [m.agent_id for m in replies
                     if m.agent_id and self._agent_project(m.agent_id) not in (None, cfg.id) and self._agent_active(m.agent_id)]
            if wrong:
                reply.content += "\n\nThe earlier agent " + ", ".join(f"`{a}`" for a in wrong) + \
                    " is still running on the other project. Stop it with `/stop <agent-id>` if it shouldn't."
        return reply, d

    # ---- intents
    def _with_chat_context(self, req: ChatRequest, cfg: ProjectConfig) -> str:
        """'and do the same on the calendar page' means nothing on its own: when a coding request in a
        topic chat refers back, prepend the last couple of requests about this project from the chat."""
        msg = req.message.strip()
        if not _REFERS_BACK.search(msg):
            return msg
        earlier = [m.content.strip() for m in self.orch.db.chat_history(req.conversation_id, limit=12)
                   if m.role == "user" and m.content.strip() and m.content.strip() != msg
                   and not m.content.startswith("/") and (m.route is None or m.route.project in (None, cfg.id))]
        if not earlier:
            return msg
        ctx = "\n".join(f"- {c[:400]}" for c in earlier[-2:])
        return f"{msg}\n\n## Earlier in this chat (what this refers to)\n{ctx}"

    async def coding_task(self, req: ChatRequest, decision: RouterDecision, *, prompt: str | None = None) -> ChatMessage:
        orch = self.orch
        cfg = orch.project_config(decision.project) if decision.project else None
        if cfg is None:
            names = ", ".join(f"`{c.id}`" for c in orch.project_configs())
            return self._reply(
                req,
                "That sounds like a coding task, but I couldn't tell which project. "
                f"Say it again with a project name, or use `/start <project> <prompt>`. Projects: {names}",
                route=decision,
            )
        if prompt is None:
            prompt = self._with_chat_context(req, cfg)
        prompt = prompt.strip()
        start_cmd = f"/start {cfg.id} {prompt}"
        if decision.risk.value == "high":
            # Deletes, prod pushes, credentials: never launch from free text. An explicit /start is the confirmation.
            return self._reply(
                req,
                f"This looks **high risk** ({decision.reason or 'delete / production / credentials'}), so I didn't "
                f"start an agent. If you're sure, run:\n\n`{start_cmd}`",
                route=decision, suggested_command=start_cmd, suggested_label=f"Start anyway on {cfg.name}",
            )
        try:
            from tanayos_router.router import wants_codex
            force_codex = wants_codex(prompt)
        except ImportError:
            force_codex = "#codex" in prompt.lower() or "--codex" in prompt.lower()
        if not force_codex and (decision.decided_by != "rules" or decision.confidence < 0.8):
            # Only clear-cut coding requests start on their own; guesses ("X looks weird") ask first.
            return self._reply(
                req,
                f"Sounds like a coding task for **{cfg.name}**: _{decision.task_title or prompt}_. "
                f"Run it on the free stack (or add `#codex` for Codex)?",
                route=decision, suggested_command=start_cmd, suggested_label=f"Start on {cfg.name}",
            )
        return await self._launch(req, cfg, prompt, decision.task_title, decision.skills or cfg.skills, decision)

    async def _run_executors(
        self, req: ChatRequest, cfg: ProjectConfig, prompt: str, title: str,
        decision: RouterDecision | None,
    ) -> ChatMessage | None:
        """Gemini/Groq/Codestral free stack or headless Codex. None = use the agent-manager path."""
        orch = self.orch
        if getattr(orch.settings, "force_fallbacks", False):
            return None
        try:
            from tanayos_router.executors import run_codex_priority, run_free_stack
            from tanayos_router.router import classify_execution, wants_codex
        except ImportError:
            return None
        force = wants_codex(prompt)
        path = cfg.path
        try:
            dec = await classify_execution(prompt, path, settings=orch.settings, force_codex=force)
            if dec.target_tier == "CODEX_PRIORITY":
                result = await asyncio.to_thread(run_codex_priority, prompt, path)
            else:
                result = await asyncio.to_thread(run_free_stack, dec.target_model, prompt, path, settings=orch.settings)
        except Exception as exc:
            log.exception("executor failed")
            return self._reply(req, f"Executor failed: `{exc!r}`", route=decision)
        task = await orch.create_task(Task(project_id=cfg.id, title=title, description=prompt))
        orch.db.set_origin(task.id, req.conversation_id)
        await orch.update_task(task, {"status": "DONE" if result.ok else "FAILED"})
        if decision is not None:
            decision.agent = "codex" if dec.target_tier == "CODEX_PRIORITY" else "free_stack"
            decision.reason = dec.reasoning
        body = result.text or result.error or "(no output)"
        head = (
            f"**{dec.target_tier}** via `{result.provider}:{result.model}` on **{cfg.name}** "
            f"for **{title}** (`{task.id}`)."
        )
        if not result.ok:
            head = f"Executor error ({result.provider}): {result.error}\n\n{head}"
        if result.stderr and result.stderr.strip() and result.stderr.strip() not in body:
            body = f"{body}\n\n```\n{result.stderr.strip()[:2000]}\n```"
        return self._reply(req, f"{head}\n\n{body}", route=decision, provider=result.provider)

    async def _launch(
        self, req: ChatRequest, cfg: ProjectConfig, prompt: str, title: str | None, skills: list[str],
        decision: RouterDecision | None,
    ) -> ChatMessage:
        orch = self.orch
        if not title:
            title = prompt.strip().splitlines()[0] if prompt.strip() else "Task"
        title = title[:120]
        executed = await self._run_executors(req, cfg, prompt, title, decision)
        if executed is not None:
            return executed
        task = await orch.create_task(Task(project_id=cfg.id, title=title, description=prompt))
        orch.db.set_origin(task.id, req.conversation_id)  # unprompted updates about it go to this chat
        if not cfg.ship.use_worktree:
            return await self._launch_in_place(req, cfg, prompt, task, skills, decision)
        try:
            agent = await orch.start_agent(cfg, prompt, task_id=task.id, skills=list(skills))
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(
                req,
                f"Created task **{task.title}** (`{task.id}`) on **{cfg.name}**, but I couldn't start an agent: "
                f"{exc} It stays in TODO.",
                route=decision,
            )
        except Exception as exc:
            log.exception("agent start failed")
            await orch.update_task(task, {"status": "FAILED"})
            return self._reply(
                req, f"Created task `{task.id}` but starting the agent failed: `{exc!r}`", route=decision
            )
        orch.db.set_origin(agent.id, req.conversation_id)
        where = f" on branch `{agent.git_branch}`" if agent.git_branch else ""
        return self._reply(
            req,
            f"Started coding agent `{agent.id}` on **{cfg.name}**{where} for task **{task.title}** "
            f"(`{task.id}`). Follow it in the terminal panel.",
            route=decision, provider="codex", agent_id=agent.id,
        )

    async def _launch_in_place(
        self, req: ChatRequest, cfg: ProjectConfig, prompt: str, task: Task, skills: list[str],
        decision: RouterDecision | None,
    ) -> ChatMessage:
        """Ship-workflow projects (no worktree): one session per folder, queue, pre-flight, checks, no pushes."""
        branch = cfg.ship.branch or "the current branch"
        try:
            res = await self.orch.ship.submit(cfg, prompt, task_id=task.id, skills=list(skills))
        except Exception as exc:
            log.exception("ship submit failed")
            await self.orch.update_task(task, {"status": "FAILED"})
            return self._reply(req, f"Created task `{task.id}` but starting the agent failed: `{exc!r}`", route=decision)
        after = ("When it finishes I'll run the checks"
                 + (f" ({', '.join(f'`{c}`' for c in cfg.ship.checks)})" if cfg.ship.checks else "")
                 + (", start the local dev server" if cfg.ship.open_local_after else "")
                 + ". Nothing gets pushed until you click Push.")
        if res.agent is not None:
            self.orch.db.set_origin(res.agent.id, req.conversation_id)
        if res.status == "started" and res.agent is not None:
            return self._reply(
                req,
                f"Started coding agent `{res.agent.id}` on **{cfg.name}**, working in place on `{branch}`, "
                f"for task **{task.title}** (`{task.id}`). {after}",
                route=decision, provider="codex", agent_id=res.agent.id,
            )
        if res.status == "queued":
            return self._reply(
                req,
                f"**{cfg.name}** already has an agent working in its folder, so task **{task.title}** (`{task.id}`) "
                f"is queued at position {res.position}. It starts automatically when the folder frees up. {after}",
                route=decision,
            )
        return self._reply(
            req,
            f"Created task **{task.title}** (`{task.id}`) on **{cfg.name}**, but couldn't start an agent:\n\n"
            f"{res.error}",
            route=decision,
        )

    async def command(self, req: ChatRequest, decision: RouterDecision) -> ChatMessage | None:
        text = req.message.strip()
        m = re.search(r"\b(stop|kill|cancel|restart)\b.*?\b(agent-[0-9a-f]+)\b", text, re.I)
        if m:
            verb = m.group(1).lower()
            return await (self._restart(req, m.group(2)) if verb == "restart" else self._stop(req, m.group(2)))
        m = re.match(r"^\s*(start|run|launch)\b\s+(?:an?\s+)?(?:agent\s+)?(?:on|in|for)?\s*(\S+)\s+(?:to\s+)?(.+)$",
                     text, re.I | re.S)
        if m:
            cfg = self.orch.resolve_project(m.group(2))
            if cfg:
                return await self._launch(req, cfg, m.group(3), None, decision.skills or cfg.skills, decision)
        cfg = self.orch.project_config(decision.project) if decision.project else None
        if cfg is not None and cfg.development and is_site_action(text.lower()):
            return await self._site(req, cfg, decision)
        if re.search(r"\b(status|show|list)\b", text, re.I):
            return self._reply(req, await fmt_status(self.orch, decision.project), route=decision)
        return None  # fall through to the answerer

    async def _site(self, req: ChatRequest, cfg: ProjectConfig, decision: RouterDecision) -> ChatMessage:
        """Start (or restart, if it's up but broken) the project's dev server; reply with a launch link."""
        ds = self.orch.devservers
        restart = re.search(r"\b(restart|refresh|reload|relaunch)\b", req.message, re.I)
        st = await asyncio.to_thread(ds.status, cfg)
        if restart and st.get("running") and st.get("managed"):
            await ds.restart(cfg)
            verb = "Restarting"
        else:
            info = await ds.ensure(cfg)
            verb = "Already up:" if info.get("state") == "ready" else "Starting"
        launch = f"/launch?project={cfg.id}"
        note = " (it was started outside TanayOS, so I left it running)" if st.get("running") and not st.get("managed") else ""
        return self._reply(
            req, f"{verb} **{cfg.name}** at {st.get('url') or 'localhost'}{note}. "
                 f"[Open it]({launch}) — the page waits until the site actually loads.",
            route=decision,
        )

    async def answer(self, req: ChatRequest, decision: RouterDecision) -> ChatMessage:
        orch = self.orch
        try:
            res = await orch.answerer.answer(
                req.message, decision, attachments=req.attachments or None,
                context=_with_integration_context(orch, project_summary(orch, decision), decision, req),
            )
        except Exception as exc:
            log.exception("answerer failed")
            return self._reply(req, f"The answer model failed: `{exc!r}`", route=decision, provider="error")
        usage = getattr(res, "usage", None)
        if usage is not None:
            await orch.usage_sink(usage)  # idempotent by id, in case the answerer already reported it
        text = getattr(res, "text", str(res))
        if getattr(res, "fallback", False) and getattr(res, "note", None):
            text += f"\n\n<sub>↪ {res.note}</sub>"  # e.g. "gemini-3.5-flash overloaded (503) → answered by local Qwen"
        return self._reply(
            req, text, route=decision,
            provider=getattr(res, "provider", None) or "unknown", handoff_url=getattr(res, "handoff_url", None),
        )

    # ---- slash commands
    async def slash(self, req: ChatRequest, cmd: str, arg: str) -> ChatMessage:
        orch = self.orch
        if cmd == "projects":
            return self._reply(req, fmt_projects(await orch.build_projects()))
        if cmd == "agents":
            agents = orch.list_agents()
            agents.sort(key=lambda a: a.status.value not in ("QUEUED", "STARTING", "RUNNING", "WAITING"))
            return self._reply(req, fmt_agents(agents, orch.agents_available))
        if cmd == "status":
            p = orch.resolve_project(arg) if arg else None
            return self._reply(req, await fmt_status(orch, p.id if p else None))
        if cmd == "usage":
            return self._reply(req, await fmt_usage(orch))
        if cmd == "models":
            return self._reply(req, await fmt_models(orch))
        if cmd == "start":
            parts = arg.split(None, 1)
            if len(parts) < 2:
                return self._reply(req, "Usage: `/start <project> <prompt>`")
            cfg = orch.resolve_project(parts[0])
            if cfg is None:
                names = ", ".join(f"`{c.id}`" for c in orch.project_configs())
                return self._reply(req, f"Unknown project `{parts[0]}`. Projects: {names}")
            return await self._launch(req, cfg, parts[1], None, cfg.skills, None)
        if cmd == "stop":
            if not arg:
                return self._reply(req, "Usage: `/stop <agent-id>`")
            return await self._stop(req, arg.split()[0])
        if cmd == "help":
            return self._reply(req, HELP)
        from . import integrations  # /calendar-confirm, … owned by integrations
        claimed = await integrations.handle_chat(self.orch, req, None)
        if claimed is not None:
            return claimed
        return self._reply(req, f"Unknown command `/{cmd}`.\n\n{HELP}")

    async def _stop(self, req: ChatRequest, agent_id: str) -> ChatMessage:
        try:
            agent = await self.orch.agent_manager.stop(agent_id)
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(req, str(exc))
        except KeyError:
            return self._reply(req, f"No agent `{agent_id}`.")
        except Exception as exc:
            return self._reply(req, f"Couldn't stop `{agent_id}`: `{exc!r}`")
        self.orch.record_agent(agent)
        return self._reply(req, f"Stopped agent `{agent.id}` ({agent.status.value}).", agent_id=agent.id)

    async def _restart(self, req: ChatRequest, agent_id: str) -> ChatMessage:
        try:
            agent = await self.orch.agent_manager.restart(agent_id)
        except fallbacks.AgentManagerUnavailable as exc:
            return self._reply(req, str(exc))
        except Exception as exc:
            return self._reply(req, f"Couldn't restart `{agent_id}`: `{exc!r}`")
        self.orch.record_agent(agent)
        return self._reply(req, f"Restarted agent `{agent.id}` ({agent.status.value}).", agent_id=agent.id)


__all__ = ["ChatService"]
