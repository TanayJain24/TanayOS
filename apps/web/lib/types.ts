// Mirror of packages/types/src/index.ts (itself a mirror of packages/py-core/tanayos_core/models.py).
// Keep in sync with docs/CONTRACTS.md. Copied (not imported) so apps/web builds standalone.


export type ProjectStatus = "ACTIVE" | "PAUSED" | "BLOCKED" | "COMPLETE" | "ARCHIVED";
export type AgentStatus = "QUEUED" | "STARTING" | "RUNNING" | "WAITING" | "COMPLETED" | "FAILED" | "STOPPED";
export type TaskStatus = "TODO" | "IN_PROGRESS" | "BLOCKED" | "WAITING" | "DONE" | "FAILED";
export type Risk = "low" | "medium" | "high";

export interface GitStatus {
  is_repo: boolean;
  branch: string | null;
  changed_files: number;
  ahead: number;
  behind: number;
  last_commit: string | null;
}

/** Why a project wants the user's attention (Project.attention, derived by the orchestrator). */
export type AttentionKind =
  | "ready_to_push"
  | "task_done"
  | "checks_failed"
  | "needs_answer"
  | "needs_work"
  | "needs_confirmation"
  | "agent_failed"
  | "deploy_failed";

export interface ProjectAttention {
  kind: AttentionKind;
  message: string;
  created_at: string;
  conversation_id?: string | null; // where the question / suggestion lives
  command?: string | null; // needs_confirmation: the suggested_command ("/start pantheon fix X")
  label?: string | null; // needs_confirmation: button text
  url?: string | null; // task_done / ready_to_push: local_url
}

export interface Project {
  id: string;
  name: string;
  path: string;
  status: ProjectStatus;
  description: string;
  aliases: string[];
  skills: string[];
  color: string | null;
  staging_url: string | null;
  last_activity: string | null;
  active_agents: number;
  active_tasks: number;
  git: GitStatus | null;
  /** Most urgent first; empty = nothing to do. Optional for older servers. */
  attention?: ProjectAttention[];
  /** Optional chat theme from projects/*.yaml (else lib/themes.ts defaults). */
  theme?: ProjectTheme | null;
}

/** `theme:` in a project's config. `background` is a CSS color or an image URL/path. */
export interface ProjectTheme {
  background?: string | null;
  accent?: string | null;
}

export interface CommandConfig { command: string; port: number | null }

/** How a finished agent's work gets checked, shown, and pushed (projects/*.yaml `ship:`).
 *  Pushes only ever happen from an explicit user click (POST .../ship/push or .../ship/promote). */
export interface ShipConfig {
  use_worktree: boolean;
  branch: string | null;
  pull_before_start: boolean;
  checks: string[];
  open_local_after: boolean;
  push_command: string | null;
  promote_command: string | null;
  promote_label: string;
}

export type ShipStage =
  | "idle"
  | "queued"
  | "agent_running"
  | "checking"
  | "checks_failed"
  | "starting_server"
  | "ready_to_push"
  | "pushing"
  | "pushed"
  | "promoting"
  | "promoted"
  | "failed";

export type ShipStepStatus = "pending" | "running" | "ok" | "failed" | "skipped";

export interface ShipStep {
  name: string; // "pull", "agent", "npm run lint", "dev server", "push", "promote"
  status: ShipStepStatus;
  detail: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ReportItem {
  title: string; // e.g. "Race the AI: countdown never starts"
  detail: string; // what was changed / why
  files: string[];
  how_to_verify: string; // concrete steps to check it on staging / localhost
  blocker: string; // for not_fixed items: what stopped it / what's needed
  checked: boolean; // back-compat: mirrors verdict === "fixed"
  /** The user's verdict while verifying on the running site. Optional for older servers (derive from `checked`). */
  verdict?: ReviewVerdict;
  /** The user's note (sent back to Claude for needs_work items). */
  note?: string;
}

export type ReviewVerdict = "unchecked" | "fixed" | "needs_work";

/** Verdict counts over ShipState.report.fixed (computed by the server on every ship change). */
export interface ReviewSummary {
  total: number;
  fixed: number;
  needs_work: number;
  unchecked: number;
}

/** POST /projects/{id}/ship/send-back */
export interface SendBackResult {
  status: "started" | "queued";
  agent_id?: string | null;
  position?: number | null;
  items: number;
}

/** Parsed from the ```ship-report JSON block Claude ends with. `commits` are filled by TanayOS from git. */
export interface ShipReport {
  summary: string;
  fixed: ReportItem[];
  not_fixed: ReportItem[];
  notes: string[];
  commits: string[]; // "abc1234 Fix countdown"
  questions?: string[]; // open questions Claude needs answered
}

export interface ShipLink { label: string; url: string }

export interface ShipState {
  project_id: string;
  stage: ShipStage;
  agent_id: string | null;
  task_id: string | null;
  steps: ShipStep[];
  local_url: string | null;
  commits_ahead: number;
  can_push: boolean;
  can_promote: boolean;
  queue: string[];
  branch: string | null; // ship.branch (required branch), null = whatever is checked out
  current_branch: string | null; // actual `git rev-parse --abbrev-ref HEAD`
  updated_at: string;
  /** Claude's end-of-run report (fixed / not fixed / notes / commits). Optional for older servers. */
  report?: ShipReport | null;
  /** [{label, url}] shown after push: staging URL, localhost. */
  links?: ShipLink[];
  /** Files the user had modified before the agent started. */
  preexisting_changes?: string[];
  /** True when an agent run finished and the result is ready to look at (local_url set). Cleared by POST /ship/ack. */
  ready_notice?: boolean;
  /** Open questions from the last run; cleared when the user replies to the project (or dismisses). */
  questions?: string[];
  /** Optional (UI asks the backend for these so dialogs can show the exact commands). */
  push_command?: string | null;
  promote_command?: string | null;
  promote_label?: string | null;
  checks?: string[];
  /** Verdict counts over report.fixed. Optional for older servers (derive from the items). */
  review?: ReviewSummary;
  /** True once a send-back run started for the current needs_work items (hides the needs_work attention). */
  sent_back?: boolean;
}

export interface DevServerStatus {
  running: boolean;
  url: string | null;
  pid: number | null;
  managed: boolean; // true only if TanayOS started it (only then can it stop it)
  listening?: boolean;
  log?: string | null;
  /** running = listening; starting = TanayOS process up, port not yet open; crashed = the managed process died. */
  state?: "running" | "starting" | "stopped" | "crashed";
  started_at?: number | null; // unix seconds (managed only)
  uptime_s?: number | null;
  command?: string | null;
  log_tail?: string | null;
  crashed?: { at: number; exit_code: number | null; detail: string } | null;
}

/** POST /dev-server/ensure + GET /dev-server/status (and the `devserver.status` event's data). */
export interface DevServerProbe {
  project_id: string;
  state: "ready" | "starting" | "failed" | "stopped";
  url: string | null;
  path?: string | null;
  detail?: string;
  elapsed_s?: number;
  managed?: boolean;
  pid?: number | null;
  log_tail?: string | null;
  /** true for a staging/review origin: nothing to start, just go there */
  remote?: boolean;
}

export interface ProjectConfig {
  id: string;
  name: string;
  path: string;
  repository?: string | null;
  default_agent?: string;
  aliases?: string[];
  description?: string;
  development?: CommandConfig | null;
  testing?: CommandConfig | null;
  build?: CommandConfig | null;
  staging_url?: string | null;
  skills?: string[];
  color?: string | null;
  theme?: ProjectTheme | null;
  ship?: ShipConfig;
  /** Extra origins (e.g. the real Vercel staging URL) the Verify extension maps to this project. */
  review_origins?: string[];
}

export interface Task {
  id: string;
  project_id: string | null;
  title: string;
  description: string;
  status: TaskStatus;
  priority: number;
  assigned_agent: string | null;
  created_at: string;
  completed_at: string | null;
  related_files: string[];
}

export interface TodoItem {
  content: string;
  status: "pending" | "in_progress" | "completed";
}

export interface SubagentInfo {
  id: string; // the Agent/Task tool_use id
  description: string;
  status: "running" | "completed" | "failed";
  started_at: string | null;
  finished_at: string | null;
}

/** Derived live from Claude's stream-json: TodoWrite gives the plan, Agent/Task tool calls give subagents. */
export interface AgentProgress {
  todos: TodoItem[];
  done: number;
  total: number;
  percent: number | null; // null until Claude writes a todo list
  current: string | null; // in_progress todo, else the latest tool activity
  subagents: SubagentInfo[];
  tool_calls: number;
}

export interface Agent {
  id: string;
  type: "claude_code" | "shell";
  project_id: string | null;
  task_id: string | null;
  model: string | null;
  process_id: number | null;
  working_directory: string;
  status: AgentStatus;
  task: string;
  started_at: string | null;
  finished_at: string | null;
  git_branch: string | null;
  worktree_path: string | null;
  exit_code: number | null;
  summary: string | null;
  /** Optional so older servers / partial upserts still type-check. */
  progress?: AgentProgress | null;
}

export type Intent =
  | "coding_task" | "system_query" | "usage_query" | "command"
  | "simple_question" | "general_question" | "image_question"
  | "file_organization" | "research";

export interface RouterDecision {
  project: string | null;
  intent: Intent;
  requires_coding_agent: boolean;
  agent: "claude_code" | "local" | "external" | "system";
  risk: Risk;
  skills: string[];
  tools: string[];
  task_title: string | null;
  confidence: number;
  reason: string;
  decided_by: "rules" | "llm" | "fallback";
}

export interface ChatAttachment { kind: "image"; mime: string; data_b64: string }

export interface ChatRequest {
  message: string;
  attachments?: ChatAttachment[];
  conversation_id?: string;
}

/** GET /api/conversations (newest first). Title is auto-set from the first user message. */
export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  /** Topic folder: a project id, "general", or a custom topic id ("topic-<slug>"). Older servers omit it (= general). */
  topic?: string;
}

/** GET /api/topics. Projects + general are implicit; custom topics are user-created only. */
export interface Topic {
  id: string;
  title: string;
  kind: "project" | "general" | "custom";
  color?: string | null;
  created_at?: string;
  conversation_count?: number;
  updated_at?: string | null;
  /** The topic's single, long-running chat (`chat-<topic-id>`). Older servers omit it. */
  conversation_id?: string | null;
}

/** One page of GET /chat/history (oldest first). */
export interface ChatHistoryPage {
  messages: ChatMessage[];
  /** More (older) messages exist before the first one. */
  has_more: boolean;
}

/** Set on an assistant reply when the exchange was filed into another chat. */
export interface ChatMove {
  from_conversation_id: string;
  to_conversation_id: string;
  topic: string;
  reason?: string | null;
  confidence?: number | null;
}

/** TanayOS thinks the exchange belongs elsewhere but wasn't confident enough to move it. */
export interface ChatSuggestMove {
  topic: string;
  conversation_id?: string | null;
  label: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  created_at: string;
  route: RouterDecision | null;
  provider: string | null;
  agent_id: string | null;
  handoff_url: string | null;
  suggested_command?: string | null;
  suggested_label?: string | null;
  moved?: ChatMove | null;
  suggest_move?: ChatSuggestMove | null;
}

export interface UsageRecord {
  id: string;
  provider: string;
  model: string;
  kind: string;
  project_id: string | null;
  task_id: string | null;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
  latency_ms: number | null;
  created_at: string;
}

export type UsageLevel = "ok" | "warn" | "high" | "critical";

export interface ClaudeUsageWindow {
  window: "5h" | "7d";
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_creation_tokens: number;
  messages: number;
  weighted_tokens: number;
  limit: number;
  percent: number;
  level: UsageLevel;
  resets_at: string | null;
}

export interface ClaudeUsageSnapshot {
  computed_at: string;
  windows: ClaudeUsageWindow[];
  by_project: Record<string, number>;
  active_sessions: number;
}

export interface ModelInfo {
  provider: string;
  name: string;
  size_bytes: number | null;
  loaded: boolean;
  available: boolean;
  requests_today: number;
  tokens_today: number;
  quota_used_today: number | null;
  quota_limit: number | null;
}

export type EventType =
  | "project.created" | "project.updated"
  | "task.created" | "task.started" | "task.updated" | "task.completed" | "task.failed"
  | "agent.started" | "agent.status" | "agent.output" | "agent.progress" | "agent.completed" | "agent.failed"
  | "model.request" | "model.response" | "model.fallback" | "integration.updated"
  | "chat.message"
  | "usage.claude" | "usage.warning"
  | "git.commit" | "git.branch.created"
  | "server.started" | "server.stopped" | "devserver.status"
  | "ship.updated";

export interface TanayEvent {
  id: string;
  type: EventType;
  ts: string;
  project_id: string | null;
  agent_id: string | null;
  task_id: string | null;
  data: Record<string, unknown>;
}

export interface HelloMessage {
  type: "hello";
  data: {
    projects: Project[];
    agents: Agent[];
    usage: ClaudeUsageSnapshot | null;
    ship?: Record<string, ShipState>; // keyed by project id, ship-enabled projects only
  };
}
