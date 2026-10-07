import { API_URL } from "./config";
import type {
  Agent,
  ChatMessage,
  ChatRequest,
  ClaudeUsageSnapshot,
  ModelInfo,
  Project,
  Task,
  TanayEvent,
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
}

export const api = {
  health: () => request<Health>("/health", { timeoutMs: 1500 }),

  projects: () => request<Project[]>("/projects"),
  project: (id: string) => request<ProjectDetail>(`/projects/${encodeURIComponent(id)}`),

  tasks: () => request<Task[]>("/tasks"),

  agents: () => request<Agent[]>("/agents"),
  startAgent: (body: { project_id: string; prompt: string; task_id?: string; use_worktree?: boolean }) =>
    request<Agent>("/agents", { method: "POST", body: json(body), timeoutMs: 30000 }),
  stopAgent: (id: string) => request<Agent>(`/agents/${id}/stop`, { method: "POST" }),
  restartAgent: (id: string) => request<Agent>(`/agents/${id}/restart`, { method: "POST", timeoutMs: 30000 }),
  sendInput: (id: string, text: string) =>
    request<{ ok: boolean }>(`/agents/${id}/input`, { method: "POST", body: json({ text }) }),
  agentOutput: (id: string, since = 0) =>
    request<{ chunks: string[]; next: number }>(`/agents/${id}/output?since=${since}`),
  agentDiff: (id: string) => request<{ diff: string }>(`/agents/${id}/diff`, { timeoutMs: 20000 }),

  chat: (body: ChatRequest) =>
    request<ChatMessage>("/chat", { method: "POST", body: json(body), timeoutMs: 180000 }),
  chatHistory: (conversationId = "default", limit = 100) =>
    request<ChatMessage[]>(`/chat/history?conversation_id=${encodeURIComponent(conversationId)}&limit=${limit}`),

  models: () => request<ModelInfo[]>("/models"),
  claudeUsage: () => request<ClaudeUsageSnapshot>("/usage/claude"),
  activity: (limit = 100, projectId?: string) =>
    request<TanayEvent[]>(`/activity?limit=${limit}${projectId ? `&project_id=${encodeURIComponent(projectId)}` : ""}`),
};
