// Mirror of packages/py-core/tanayos_core/models.py — keep in sync. See docs/CONTRACTS.md.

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

/** Why a project wants the user's attention (Project.attention; orchestrator attention.py). */
export type AttentionKind = "ready_to_push" | "task_done" | "checks_failed" | "needs_answer" | "needs_work" | "needs_confirmation" | "agent_failed" | "deploy_failed";

export interface ProjectAttention {
  kind: AttentionKind;
  message: string;
  created_at: string;
  conversation_id: string | null; // where the question / suggestion lives
  command: string | null; // needs_confirmation: the suggested_command ("/start pantheon fix X")
  label: string | null; // needs_confirmation: button text
  url: string | null; // task_done / ready_to_push: local_url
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
  attention: ProjectAttention[]; // most urgent first; empty = nothing to do
}

export interface CommandConfig { command: string; port: number | null }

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
  ship?: ShipConfig;
  review_origins?: string[]; // extra origins (e.g. the real Vercel staging URL) for GET /review/match
}

/** projects/*.yaml `ship:` block. Pushes only ever happen from an explicit user click. */
export interface ShipConfig {
  use_worktree: boolean; // default false: agent edits the project folder in place (one session per folder, extra requests queue)
  branch: string | null; // required current branch (e.g. "staging"); null = whatever is checked out
  pull_before_start: boolean;
  checks: string[]; // e.g. ["npm run lint", "npm run typecheck"]
  open_local_after: boolean;
  push_command: string | null; // e.g. "git push origin staging"
  promote_command: string | null; // e.g. "git push origin origin/staging:main"
  promote_label: string;
}

export type ShipStage =
  | "idle" | "queued" | "agent_running" | "checking" | "checks_failed" | "starting_server"
  | "ready_to_push" | "pushing" | "pushed" | "promoting" | "promoted" | "failed";

export interface ShipStep {
  name: string; // "branch", "pull", "workspace", "agent", "npm run lint", "dev server", "commits", "push", "promote"
  status: "pending" | "running" | "ok" | "failed" | "skipped";
  detail: string; // last ~40 lines of output or an explanation
  started_at: string | null;
  finished_at: string | null;
}

export interface ReportItem {
  title: string;
  detail: string;
  files: string[];
  how_to_verify: string; // concrete steps on the running site
  blocker: string; // not_fixed items: what stopped it / what's needed
  verdict: ReviewVerdict; // set via POST .../ship/report/verdict (side panel)
  note: string; // the user's note (sent back to Claude for needs_work items)
  checked: boolean; // back-compat: mirrors verdict === "fixed" (POST .../ship/report/check sets fixed/unchecked)
}

export type ReviewVerdict = "unchecked" | "fixed" | "needs_work";

/** Verdict counts over ShipState.report.fixed (recomputed on every change). */
export interface ReviewSummary {
  total: number;
  fixed: number;
  needs_work: number;
  unchecked: number;
}

/** Parsed from the ```ship-report JSON block Claude ends with; commits filled from git. */
export interface ShipReport {
  summary: string;
  fixed: ReportItem[];
  not_fixed: ReportItem[];
  notes: string[]; // "No structured report: ..." when Claude didn't produce a valid block
  commits: string[]; // "abc1234 Fix countdown"
  questions: string[]; // open questions for the user ([] when none)
}

export interface ShipLink {
  label: string; // "Local" | "Staging"
  url: string;
}

export interface ShipState {
  project_id: string;
  stage: ShipStage;
  agent_id: string | null;
  task_id: string | null;
  steps: ShipStep[];
  local_url: string | null;
  commits_ahead: number; // local branch vs origin/<branch>
  can_push: boolean;
  can_promote: boolean;
  queue: string[]; // prompts waiting for the folder
  report: ShipReport | null; // set when the agent completes
  links: ShipLink[]; // set at ready_to_push and after push: Local, plus Staging when it differs
  preexisting_changes: string[]; // files the user had modified/untracked before the agent started
  branch: string | null; // ship.branch (required)
  current_branch: string | null; // actual `git rev-parse --abbrev-ref HEAD`
  ready_notice: boolean; // run finished with local_url: show "Task done — Open localhost"; clear via POST .../ship/ack
  questions: string[]; // open questions from the last run; cleared by a chat reply to the project / attention clear / next run
  review: ReviewSummary;
  sent_back: boolean; // a send-back run started for the current needs_work items (hides the needs_work attention)
  updated_at: string;
}

/** GET /api/review/match?url=... */
export interface ReviewMatch {
  project_id: string;
  project_name: string;
  ship: ShipState;
}

/** POST /api/projects/{id}/ship/report/verdict body */
export interface ReportVerdictRequest {
  section: "fixed" | "not_fixed";
  index: number;
  verdict: ReviewVerdict;
  note?: string; // omitted = keep the current note
}

/** POST /api/projects/{id}/ship/send-back {note?} response */
export interface SendBackResult {
  status: "started" | "queued";
  agent_id?: string; // when started
  position?: number; // 1-based queue position when queued
  items: number; // how many needs_work items were sent
}

export interface DevServerStatus {
  running: boolean;
  url: string | null;
  pid: number | null;
  managed: boolean; // true only if TanayOS started it (only then can it stop it)
  listening?: boolean;
  log?: string | null;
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

/** Live from Claude's stream-json; also the data of the "agent.progress" event. */
export interface AgentProgress {
  todos: TodoItem[];
  done: number;
  total: number;
  percent: number | null; // null until Claude writes a todo list
  current: string | null; // in_progress todo, else latest tool activity ("Editing server.py")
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
  summary: string | null; // final result text, ship-report block stripped
  progress: AgentProgress;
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

export interface Conversation {
  id: string; // "chat-<topic>" (one chat per topic); old ids are aliased to it server-side
  title: string; // canonical chats are named after their topic
  created_at: string;
  updated_at: string;
  message_count: number;
  topic: string; // project id | "general" | custom "topic-<slug>"
  canonical?: boolean; // true for the topic's single chat (can be cleared, not deleted)
}

export interface Topic {
  id: string; // project id | "general" | "topic-<slug>"
  title: string;
  kind: "project" | "general" | "custom";
  color?: string | null;
  created_at?: string | null;
  conversation_id?: string | null; // the topic's single chat: "chat-<id>"
  conversation_count: number;
  message_count?: number;
  updated_at?: string | null; // the topic chat's updated_at
  last_message_at?: string | null; // newest message (unread = last_message_at > last seen)
}

/** GET /chat/history?conversation_id&before=<msg id | ISO ts>&limit=50 (or &paged=1 for the newest page). */
export interface ChatHistoryPage {
  conversation_id: string; // resolved (canonical) chat id
  messages: ChatMessage[]; // oldest first
  has_more: boolean; // older messages exist before messages[0]
}

/** POST /conversations/{id}/clear */
export interface ConversationCleared extends Conversation {
  cleared: number;
}

/** DELETE /topics/{id} (custom only; deletes its chat + messages) */
export interface TopicDeleted {
  deleted: string;
  deleted_conversation_id: string;
  deleted_messages: number;
  moved_to_general: 0;
}

export interface ChatMove {
  from_conversation_id: string;
  to_conversation_id: string;
  topic: string;
  reason: string;
  confidence: number;
}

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
  moved?: ChatMove | null; // exchange filed into another chat (conversation_id is the destination)
  suggest_move?: ChatSuggestMove | null; // "Move to X" suggestion; nothing moved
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
