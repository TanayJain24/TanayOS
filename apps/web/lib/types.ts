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
  /** Optional (UI asks the backend for these so dialogs can show the exact commands). */
  push_command?: string | null;
  promote_command?: string | null;
  promote_label?: string | null;
  checks?: string[];
}

export interface DevServerStatus {
  running: boolean;
  url: string | null;
  pid: number | null;
  managed: boolean; // true only if TanayOS started it (only then can it stop it)
  listening?: boolean;
  log?: string | null;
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
  ship?: ShipConfig;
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
  | "agent.started" | "agent.status" | "agent.output" | "agent.completed" | "agent.failed"
  | "model.request" | "model.response"
  | "chat.message"
  | "usage.claude" | "usage.warning"
  | "git.commit" | "git.branch.created"
  | "server.started" | "server.stopped"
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
