import { API_URL } from "./config";
import type {
  Agent,
  AttentionKind,
  ChatHistoryPage,
  ChatMessage,
  ChatRequest,
  ClaudeUsageSnapshot,
  Conversation,
  DevServerProbe,
  DevServerStatus,
  ModelInfo,
  Project,
  ProjectConfig,
  ReviewVerdict,
  SendBackResult,
  ShipConfig,
  ShipState,
  Task,
  TanayEvent,
  Topic,
} from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit & { timeoutMs?: number } = {}): Promise<T> {
  const { timeoutMs = 8000, ...rest } = init;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${API_URL}/api${path}`, {
      ...rest,
      signal: ctrl.signal,
      // Only send Content-Type with a body so simple GETs avoid a CORS preflight.
      headers: { ...(rest.body ? { "Content-Type": "application/json" } : {}), ...(rest.headers || {}) },
    });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const body = await res.json();
        detail = body?.detail ? String(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : detail;
      } catch {
        /* ignore */
      }
      throw new ApiError(detail || `HTTP ${res.status}`, res.status);
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

const json = (body: unknown) => JSON.stringify(body);

export interface Health {
  ok: boolean;
  ollama: boolean;
  gemini: boolean;
  claude_cli: boolean;
}

export interface ProjectDetail {
  project: Project;
  agents: Agent[];
  tasks: Task[];
  activity: TanayEvent[];
  /** Ship workflow state (null when the project has none). */
  ship?: ShipState | null;
  /** The project's `ship:` config so the UI can show the exact push/promote commands. */
  ship_config?: ShipConfig | null;
  /** Alternatively the whole ProjectConfig; `config.ship` is read if `ship_config` is absent. */
  config?: ProjectConfig | null;
}

const pid = (id: string) => encodeURIComponent(id);

type RawHistory = ChatMessage[] | { messages?: ChatMessage[]; has_more?: boolean };
const byTime = (a: ChatMessage, b: ChatMessage) => (a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0);

/** GET /chat/history, whichever shape the server answers with (a bare list on older servers, or {messages, has_more}). */
async function historyPage(conversationId: string, limit: number, before?: string | null): Promise<ChatHistoryPage> {
  // paged=1 → {conversation_id, messages, has_more}; older servers ignore it and answer a plain list
  const q = new URLSearchParams({ conversation_id: conversationId, limit: String(limit), paged: "1" });
  if (before) q.set("before", before);
  const raw = await request<RawHistory>(`/chat/history?${q}`);
  const list = Array.isArray(raw) ? raw : (raw?.messages ?? []);
  const messages = [...list].sort(byTime);
  const has_more = !Array.isArray(raw) && typeof raw?.has_more === "boolean" ? raw.has_more : list.length >= limit;
  return { messages, has_more };
}

export interface QueuedStart {
  queued: true;
  position: number;
  task_id: string | null;
  ship: ShipState | null;
}

export const api = {
  health: () => request<Health>("/health", { timeoutMs: 1500 }),

  projects: () => request<Project[]>("/projects"),
  project: (id: string) => request<ProjectDetail>(`/projects/${encodeURIComponent(id)}`),

  ship: (id: string) => request<ShipState>(`/projects/${pid(id)}/ship`),
  shipChecks: (id: string) => request<ShipState>(`/projects/${pid(id)}/ship/checks`, { method: "POST", timeoutMs: 300000 }),
  shipPush: (id: string) =>
    request<ShipState>(`/projects/${pid(id)}/ship/push`, { method: "POST", body: json({ confirm: true }), timeoutMs: 120000 }),
  shipPromote: (id: string) =>
    request<ShipState>(`/projects/${pid(id)}/ship/promote`, {
      method: "POST",
      body: json({ confirm: true, verified_staging: true }),
      timeoutMs: 120000,
    }),
  /** Tick / untick a report item while verifying. Returns the updated ShipState. */
  shipReportCheck: (id: string, body: { section: "fixed" | "not_fixed"; index: number; checked: boolean }) =>
    request<ShipState>(`/projects/${pid(id)}/ship/report/check`, { method: "POST", body: json(body) }),
  /** Verdict on a report item (✓ fixed / ✗ needs work / back to unchecked) + the user's note. Returns the updated ShipState. */
  shipReportVerdict: (id: string, body: { section: "fixed" | "not_fixed"; index: number; verdict: ReviewVerdict; note?: string }) =>
    request<ShipState>(`/projects/${pid(id)}/ship/report/verdict`, { method: "POST", body: json(body) }),
  /** Start (or queue) a follow-up Claude run for every needs_work item. 409 when there are none. */
  shipSendBack: (id: string, note?: string) =>
    request<SendBackResult>(`/projects/${pid(id)}/ship/send-back`, { method: "POST", body: json(note ? { note } : {}), timeoutMs: 60000 }),
  devServer: (id: string) => request<DevServerStatus>(`/projects/${pid(id)}/dev-server`),
  /** Clear the "Task done" notice. Returns the updated ShipState. */
  shipAck: (id: string) => request<ShipState>(`/projects/${pid(id)}/ship/ack`, { method: "POST" }),
  clearAttention: (id: string, kind?: AttentionKind) =>
    request<Project>(`/projects/${pid(id)}/attention/clear`, { method: "POST", body: json(kind ? { kind } : {}) }),
  /** `open: false` — the server never opens a browser; the UI opens the URL itself on a user click. */
  devServerStart: (id: string) =>
    request<DevServerStatus>(`/projects/${pid(id)}/dev-server/start`, { method: "POST", body: json({ open: false }), timeoutMs: 150000 }),
  devServerStop: (id: string) => request<DevServerStatus>(`/projects/${pid(id)}/dev-server/stop`, { method: "POST", timeoutMs: 20000 }),
  devServerRestart: (id: string) =>
    request<DevServerStatus>(`/projects/${pid(id)}/dev-server/restart`, { method: "POST", timeoutMs: 30000 }),
  /** Start the site if it's down; returns at once ({state: ready|starting|failed}). 400 for a foreign URL. */
  devServerEnsure: (id: string, target: { path?: string | null; url?: string | null }) =>
    request<DevServerProbe>(`/projects/${pid(id)}/dev-server/ensure`, { method: "POST", body: json(target), timeoutMs: 20000 }),
  devServerProbe: (id: string, target: { path?: string | null; url?: string | null }) => {
    const q = new URLSearchParams();
    if (target.path) q.set("path", target.path);
    if (target.url) q.set("url", target.url);
    const qs = q.toString();
    return request<DevServerProbe>(`/projects/${pid(id)}/dev-server/status${qs ? `?${qs}` : ""}`, { timeoutMs: 10000 });
  },

  tasks: () => request<Task[]>("/tasks"),

  agents: () => request<Agent[]>("/agents"),
  /** 200 → Agent; 202 → queued behind the agent already editing the folder; 409 → branch check / pull failed. */
  startAgent: (body: { project_id: string; prompt: string; task_id?: string; use_worktree?: boolean }) =>
    request<Agent | QueuedStart>("/agents", { method: "POST", body: json(body), timeoutMs: 60000 }),
  stopAgent: (id: string) => request<Agent>(`/agents/${id}/stop`, { method: "POST" }),
  restartAgent: (id: string) => request<Agent>(`/agents/${id}/restart`, { method: "POST", timeoutMs: 30000 }),
  sendInput: (id: string, text: string) =>
    request<{ ok: boolean }>(`/agents/${id}/input`, { method: "POST", body: json({ text }) }),
  agentOutput: (id: string, since = 0) =>
    request<{ chunks: string[]; next: number }>(`/agents/${id}/output?since=${since}`),
  agentDiff: (id: string) => request<{ diff: string }>(`/agents/${id}/diff`, { timeoutMs: 20000 }),

  chat: (body: ChatRequest) =>
    request<ChatMessage>("/chat", { method: "POST", body: json(body), timeoutMs: 180000 }),
  conversations: () => request<Conversation[]>("/conversations"),
  createConversation: (body: { title?: string; topic?: string } = {}) =>
    request<Pick<Conversation, "id" | "title"> & Partial<Conversation>>("/conversations", { method: "POST", body: json(body) }),
  renameConversation: (id: string, title: string) =>
    request<Partial<Conversation>>(`/conversations/${encodeURIComponent(id)}`, { method: "PATCH", body: json({ title }) }),
  /** Move a whole chat into another topic folder. */
  setConversationTopic: (id: string, topic: string) =>
    request<Partial<Conversation>>(`/conversations/${encodeURIComponent(id)}`, { method: "PATCH", body: json({ topic }) }),
  /** Move individual messages (an auto-filed exchange) into another conversation. */
  moveMessages: (messageIds: string[], toConversationId: string) =>
    request<{ moved: number }>("/chat/move", { method: "POST", body: json({ message_ids: messageIds, to_conversation_id: toConversationId }) }),

  topics: () => request<Topic[]>("/topics"),
  createTopic: (title: string) => request<Topic>("/topics", { method: "POST", body: json({ title }) }),
  renameTopic: (id: string, title: string) => request<Topic>(`/topics/${encodeURIComponent(id)}`, { method: "PATCH", body: json({ title }) }),
  deleteTopic: (id: string) => request<unknown>(`/topics/${encodeURIComponent(id)}`, { method: "DELETE" }),
  deleteConversation: (id: string) => request<unknown>(`/conversations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** The newest `limit` messages (oldest first). */
  chatHistory: async (conversationId = "default", limit = 200) => (await historyPage(conversationId, limit)).messages,
  /** One page of a long chat: the newest page, or the page before `before` (a message id or ISO timestamp). */
  chatPage: (conversationId: string, opts: { limit?: number; before?: string | null } = {}) =>
    historyPage(conversationId, opts.limit ?? 50, opts.before),
  /** Delete a topic chat's messages (the chat itself stays). */
  clearConversation: (id: string) => request<unknown>(`/conversations/${encodeURIComponent(id)}/clear`, { method: "POST" }),

  models: () => request<ModelInfo[]>("/models"),
  claudeUsage: () => request<ClaudeUsageSnapshot>("/usage/claude"),
  activity: (limit = 100, projectId?: string) =>
    request<TanayEvent[]>(`/activity?limit=${limit}${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ""}`),
};
