"""Shared TanayOS domain models. Mirrored in packages/types/src/index.ts — keep both in sync."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


class ProjectStatus(str, Enum):
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    BLOCKED = "BLOCKED"
    COMPLETE = "COMPLETE"
    ARCHIVED = "ARCHIVED"


class AgentStatus(str, Enum):
    QUEUED = "QUEUED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    WAITING = "WAITING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"


class TaskStatus(str, Enum):
    TODO = "TODO"
    IN_PROGRESS = "IN_PROGRESS"
    BLOCKED = "BLOCKED"
    WAITING = "WAITING"
    DONE = "DONE"
    FAILED = "FAILED"


class Risk(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# ---------- Project config (projects/*.yaml) ----------

class CommandConfig(BaseModel):
    command: str
    port: int | None = None


class ShipConfig(BaseModel):
    """How a finished agent's work gets checked, shown, and pushed. Pushes only ever happen
    from an explicit user click in the UI (POST .../ship/push or .../ship/promote with confirm=true)."""
    use_worktree: bool = False  # default: edit the project folder in place, like coding in it yourself (one session at a time)
    branch: str | None = None  # required current branch when use_worktree is false (e.g. "staging")
    pull_before_start: bool = False  # `git pull --ff-only` before each agent run
    checks: list[str] = []  # run in order after the agent completes, e.g. ["npm run lint", "npm run typecheck"]
    open_local_after: bool = False  # ensure `development` server is up after checks (sets local_url; never opens a browser)
    push_command: str | None = None  # e.g. "git push origin staging" (user clicks "Push to staging")
    promote_command: str | None = None  # e.g. "git push origin origin/staging:main" (needs push first + confirm)
    promote_label: str = "Promote to main"


class ProjectConfig(BaseModel):
    id: str
    name: str
    path: str  # absolute or ~-prefixed
    repository: str | None = None
    default_agent: str = "codex"
    aliases: list[str] = []  # extra words the router should match ("evo", "sim")
    description: str = ""
    development: CommandConfig | None = None
    testing: CommandConfig | None = None
    build: CommandConfig | None = None
    staging_url: str | None = None
    skills: list[str] = []
    color: str | None = None  # hex accent for the UI node
    ship: ShipConfig = ShipConfig()
    # extra origins (scheme+host+port, e.g. the real Vercel staging URL) that map to this project for
    # GET /api/review/match (the Chrome side panel's "which project is this tab?")
    review_origins: list[str] = []


ShipStage = Literal[
    "idle",            # nothing pending
    "queued",          # agent waiting for the project folder to free up
    "agent_running",
    "checking",        # running ship.checks
    "checks_failed",
    "starting_server",
    "ready_to_push",   # checks passed, local server up; waiting for the user's "Push" click
    "pushing",
    "pushed",          # on the remote branch; waiting for the user to verify staging and promote
    "promoting",
    "promoted",
    "failed",
]


class ShipStep(BaseModel):
    name: str  # "pull", "agent", "npm run lint", "dev server", "push", "promote"
    status: Literal["pending", "running", "ok", "failed", "skipped"] = "pending"
    detail: str = ""  # last lines of output or an explanation
    started_at: datetime | None = None
    finished_at: datetime | None = None


ReviewVerdict = Literal["unchecked", "fixed", "needs_work"]


class ReviewSummary(BaseModel):
    """Counts over ShipState.report.fixed (recomputed on every ship state change)."""
    total: int = 0
    fixed: int = 0
    needs_work: int = 0
    unchecked: int = 0


class ReportItem(BaseModel):
    title: str  # e.g. "Race the AI: countdown never starts"
    detail: str = ""  # what was changed / why
    files: list[str] = []
    how_to_verify: str = ""  # concrete steps to check it on staging / localhost
    blocker: str = ""  # for not_fixed items: what stopped it / what's needed
    verdict: ReviewVerdict = "unchecked"  # the user's verdict while verifying on the running site
    note: str = ""  # the user's note (sent back to Claude for needs_work items)
    checked: bool = False  # back-compat: mirrors verdict == "fixed"

    @model_validator(mode="before")
    @classmethod
    def _legacy_checked(cls, data: Any) -> Any:
        # state saved before verdicts existed: checked=True means the user verified it
        if isinstance(data, dict) and "verdict" not in data and data.get("checked"):
            data = {**data, "verdict": "fixed"}
        return data

    @model_validator(mode="after")
    def _mirror_checked(self) -> "ReportItem":
        self.checked = self.verdict == "fixed"
        return self

    def set_verdict(self, verdict: ReviewVerdict, note: str | None = None) -> None:
        self.verdict = verdict
        self.checked = verdict == "fixed"
        if note is not None:
            self.note = note


class ShipReport(BaseModel):
    """Parsed from the ```ship-report JSON block Claude is asked to end with (see ShipService)."""
    summary: str = ""
    fixed: list[ReportItem] = []
    not_fixed: list[ReportItem] = []
    notes: list[str] = []  # anything else the user must know (migrations, env, pre-existing changes)
    commits: list[str] = []  # "abc1234 Fix countdown" filled by TanayOS from git, not by Claude
    questions: list[str] = []  # open questions Claude needs the user to answer before it can continue


class ShipState(BaseModel):
    project_id: str
    stage: ShipStage = "idle"
    agent_id: str | None = None
    task_id: str | None = None
    steps: list[ShipStep] = []
    local_url: str | None = None
    commits_ahead: int = 0  # local branch vs its remote, so the user sees what a push would send
    can_push: bool = False
    can_promote: bool = False
    queue: list[str] = []  # prompts waiting for the folder
    report: ShipReport | None = None
    links: list[dict[str, str]] = []  # [{label, url}] shown after push: staging URL, localhost
    preexisting_changes: list[str] = []  # files the user had modified before the agent started
    branch: str | None = None  # ship.branch (what the folder must be on)
    current_branch: str | None = None  # what `git rev-parse --abbrev-ref HEAD` says right now
    # True once a run finished (ready_to_push / idle) with a local_url: the UI shows "Task done — Open localhost".
    # Cleared by POST /api/projects/{id}/ship/ack or when the next run starts. TanayOS never opens the browser itself.
    ready_notice: bool = False
    # Open questions from the last run (report.questions, else a trailing "…?" addressed to the user).
    # Cleared when the user sends a chat message routed to this project, by POST .../attention/clear, or the next run.
    questions: list[str] = []
    review: ReviewSummary = ReviewSummary()  # verdict counts over report.fixed
    # True once a send-back run (POST .../ship/send-back) started for the current needs_work items: hides the
    # needs_work attention. Reset when the user marks another item needs_work or a new report arrives.
    sent_back: bool = False
    updated_at: datetime = Field(default_factory=now)

    def recompute_review(self) -> ReviewSummary:
        items = self.report.fixed if self.report else []
        self.review = ReviewSummary(
            total=len(items),
            fixed=sum(1 for i in items if i.verdict == "fixed"),
            needs_work=sum(1 for i in items if i.verdict == "needs_work"),
            unchecked=sum(1 for i in items if i.verdict == "unchecked"),
        )
        return self.review


# ---------- Runtime entities (SQLite) ----------

class GitStatus(BaseModel):
    is_repo: bool = True
    branch: str | None = None
    changed_files: int = 0
    ahead: int = 0
    behind: int = 0
    last_commit: str | None = None


AttentionKind = Literal[
    "ready_to_push",       # ship stage ready_to_push: review, then click Push
    "task_done",           # ShipState.ready_notice: a run finished, localhost is up
    "checks_failed",       # ship stage checks_failed
    "needs_answer",        # the agent ended by asking the user something (ShipState.questions)
    "needs_work",          # the user marked report items needs_work and hasn't sent them back yet
    "needs_confirmation",  # latest assistant chat message for the project has an unclicked suggested_command
    "agent_failed",        # ship stage failed
    "deploy_failed",       # latest production deploy failed (deploys integration)
]


class ProjectAttention(BaseModel):
    """Why a project wants the user's attention (derived on read; see AttentionService)."""
    kind: AttentionKind
    message: str  # one line, e.g. "Which table do you mean: drills or practice_runs?"
    created_at: datetime = Field(default_factory=now)
    conversation_id: str | None = None  # where the question / suggestion lives
    command: str | None = None  # needs_confirmation: the suggested_command ("/start pantheon fix X")
    label: str | None = None  # needs_confirmation: the button text
    url: str | None = None  # task_done / ready_to_push: local_url


class Project(BaseModel):
    id: str
    name: str
    path: str
    status: ProjectStatus = ProjectStatus.ACTIVE
    description: str = ""
    aliases: list[str] = []
    skills: list[str] = []
    color: str | None = None
    staging_url: str | None = None
    last_activity: datetime | None = None
    # derived by the orchestrator on read:
    active_agents: int = 0
    active_tasks: int = 0
    git: GitStatus | None = None
    attention: list[ProjectAttention] = []  # most urgent first; empty = nothing to do


class Task(BaseModel):
    id: str = Field(default_factory=lambda: new_id("task"))
    project_id: str | None = None
    title: str
    description: str = ""
    status: TaskStatus = TaskStatus.TODO
    priority: int = 2  # 1 high, 2 normal, 3 low
    assigned_agent: str | None = None
    created_at: datetime = Field(default_factory=now)
    completed_at: datetime | None = None
    related_files: list[str] = []


class TodoItem(BaseModel):
    content: str
    status: Literal["pending", "in_progress", "completed"] = "pending"


class SubagentInfo(BaseModel):
    id: str  # the Agent/Task tool_use id
    description: str = ""
    status: Literal["running", "completed", "failed"] = "running"
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AgentProgress(BaseModel):
    """Derived live from Claude's stream-json: TodoWrite gives the plan, Agent/Task tool calls give subagents."""
    todos: list[TodoItem] = []
    done: int = 0
    total: int = 0
    percent: float | None = None  # None until Claude writes a todo list
    current: str | None = None  # in_progress todo, else the latest tool activity ("Editing server.py")
    subagents: list[SubagentInfo] = []
    tool_calls: int = 0


class Agent(BaseModel):
    id: str = Field(default_factory=lambda: new_id("agent"))
    type: Literal["codex", "free_stack", "shell", "claude_code"] = "codex"
    project_id: str | None = None
    task_id: str | None = None
    model: str | None = None
    process_id: int | None = None
    working_directory: str
    status: AgentStatus = AgentStatus.QUEUED
    task: str = ""  # the prompt / goal
    started_at: datetime | None = None
    finished_at: datetime | None = None
    git_branch: str | None = None
    worktree_path: str | None = None
    exit_code: int | None = None
    summary: str | None = None  # final result text when available
    progress: AgentProgress = AgentProgress()


# ---------- Router ----------

Intent = Literal[
    "coding_task",       # -> free stack or Codex CLI
    "system_query",      # what's running / agents / tasks -> deterministic state, no LLM
    "usage_query",       # model usage -> deterministic
    "command",           # start/stop/open things -> deterministic
    "simple_question",   # local model answers (with project context)
    "general_question",  # world knowledge / homework -> Gemini API, fall back to local
    "image_question",    # has an image -> vision chain
    "file_organization",
    "research",
]


class RouterDecision(BaseModel):
    project: str | None = None
    intent: Intent
    requires_coding_agent: bool = False
    agent: Literal["codex", "free_stack", "local", "external", "system", "claude_code"] = "local"
    risk: Risk = Risk.LOW
    skills: list[str] = []
    tools: list[str] = []
    task_title: str | None = None  # short title if a Task should be created
    confidence: float = 0.5
    reason: str = ""  # one line, shown in the UI
    decided_by: Literal["rules", "llm", "fallback"] = "rules"


# ---------- Chat ----------

class ChatAttachment(BaseModel):
    kind: Literal["image"] = "image"
    mime: str = "image/png"
    data_b64: str


class ChatRequest(BaseModel):
    message: str
    attachments: list[ChatAttachment] = []
    conversation_id: str = "default"


class ChatMove(BaseModel):
    """Set on an assistant reply when the exchange was filed into another (topic) chat."""
    from_conversation_id: str
    to_conversation_id: str
    topic: str
    reason: str = ""
    confidence: float = 0.0


class ChatSuggestMove(BaseModel):
    """TanayOS thinks the exchange belongs to another topic but isn't sure: the UI offers a "Move to X" button."""
    topic: str
    conversation_id: str | None = None  # that topic's chat ("chat-<topic>")
    label: str = ""


class Topic(BaseModel):
    """Sidebar entry. Projects and "general" are implicit; custom topics are user-created (id "topic-<slug>").
    Each topic has exactly one chat, `conversation_id` = "chat-<id>" (docs/CONTRACTS.md "One chat per topic")."""
    id: str
    title: str
    kind: Literal["project", "general", "custom"]
    color: str | None = None
    created_at: datetime | None = None
    conversation_id: str | None = None  # the topic's single (canonical) chat
    conversation_count: int = 0
    message_count: int = 0
    updated_at: datetime | None = None  # the topic chat's updated_at
    last_message_at: datetime | None = None  # newest message (unread = last_message_at > last seen)


class ChatMessage(BaseModel):
    id: str = Field(default_factory=lambda: new_id("msg"))
    conversation_id: str = "default"
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: datetime = Field(default_factory=now)
    route: RouterDecision | None = None
    provider: str | None = None  # "ollama:qwen3:8b" | "gemini:<model>" | "system" | "codex" | "groq" | "mistral"
    agent_id: str | None = None  # set if this message launched an agent
    handoff_url: str | None = None  # e.g. "https://chatgpt.com/" when we hand off to ChatGPT
    suggested_command: str | None = None  # e.g. "/start pantheon fix X": UI shows a button that sends it
    suggested_label: str | None = None  # button text, e.g. "Start Codex on Pantheon"
    moved: ChatMove | None = None  # the exchange was filed into another chat (UI: Undo / Keep here)
    suggest_move: ChatSuggestMove | None = None  # not confident: UI shows "Move to X"


# ---------- Usage ----------

class UsageRecord(BaseModel):
    id: str = Field(default_factory=lambda: new_id("use"))
    provider: str  # ollama | gemini | groq | mistral | codex
    model: str
    kind: str = "chat"  # chat | classify | vision | agent
    project_id: str | None = None
    task_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    latency_ms: int | None = None
    created_at: datetime = Field(default_factory=now)


UsageLevel = Literal["ok", "warn", "high", "critical"]


class ClaudeUsageWindow(BaseModel):
    window: Literal["5h", "7d"]
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    messages: int
    weighted_tokens: int  # input + output + cache_creation (cache reads excluded)
    limit: int  # configured threshold
    percent: float
    level: UsageLevel
    resets_at: datetime | None = None


class ClaudeUsageSnapshot(BaseModel):
    computed_at: datetime = Field(default_factory=now)
    windows: list[ClaudeUsageWindow]
    by_project: dict[str, int] = {}  # weighted tokens in the 5h window, keyed by project id or cwd
    active_sessions: int = 0


class ModelInfo(BaseModel):
    provider: str
    name: str
    size_bytes: int | None = None
    loaded: bool = False
    available: bool = True
    requests_today: int = 0
    tokens_today: int = 0
    quota_used_today: int | None = None  # e.g. gemini daily requests
    quota_limit: int | None = None


# ---------- Events ----------

EventType = Literal[
    "project.created", "project.updated",
    "task.created", "task.started", "task.updated", "task.completed", "task.failed",
    "agent.started", "agent.status", "agent.output", "agent.progress", "agent.completed", "agent.failed",
    "model.request", "model.response", "model.fallback",
    "integration.updated",
    "chat.message",
    "usage.claude", "usage.warning",
    "git.commit", "git.branch.created",
    "server.started", "server.stopped", "devserver.status",
    "ship.updated",
]


class Event(BaseModel):
    id: str = Field(default_factory=lambda: new_id("evt"))
    type: EventType
    ts: datetime = Field(default_factory=now)
    project_id: str | None = None
    agent_id: str | None = None
    task_id: str | None = None
    data: dict[str, Any] = {}
