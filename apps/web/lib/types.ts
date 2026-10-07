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
  | "server.started" | "server.stopped";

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
  data: { projects: Project[]; agents: Agent[]; usage: ClaudeUsageSnapshot | null };
}
