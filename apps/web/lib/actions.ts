"use client";

// User actions. Each one talks to the orchestrator in live mode and degrades to
// mock behaviour when the backend is offline.

import { api, type ProjectDetail } from "./api";
import { emitMockEvent, mockEcho, registerMockAgent } from "./live";
import { MOCK_DIFF, mockId, mockReply } from "./mock";
import { isAgentActive, useStore } from "./store";
import type { Agent, ChatAttachment, ChatMessage } from "./types";

const get = () => useStore.getState();
const isLive = () => get().mode === "live";

export async function sendChat(message: string, attachments: ChatAttachment[] = []): Promise<ChatMessage | null> {
  const now = Date.now();
  get().addChat({
    id: `local_${now}`,
    conversation_id: "default",
    role: "user",
    content: message || (attachments.length ? "[image]" : ""),
    created_at: new Date(now).toISOString(),
    route: null,
    provider: null,
    agent_id: null,
    handoff_url: null,
  });
  get().set({ chatPending: true });
  try {
    if (isLive()) {
      const reply = await api.chat({ message, attachments, conversation_id: "default" });
      get().addChat(reply);
      return reply;
    }
    await new Promise((r) => setTimeout(r, 450 + Math.random() * 500));
    const { reply, agent } = mockReply(message, get().projects, attachments.length > 0, Date.now());
    if (agent) registerMockAgent(agent);
    get().addChat(reply);
    return reply;
  } catch (err) {
    const msg: ChatMessage = {
      id: mockId("err"),
      conversation_id: "default",
      role: "system",
      content: `Request failed: ${err instanceof Error ? err.message : String(err)}`,
      created_at: new Date().toISOString(),
      route: null,
      provider: null,
      agent_id: null,
      handoff_url: null,
    };
    get().addChat(msg);
    return null;
  } finally {
    get().set({ chatPending: false });
  }
}

export async function startAgent(projectId: string, prompt: string, useWorktree = false): Promise<Agent> {
  if (isLive()) {
    const agent = await api.startAgent({ project_id: projectId, prompt, use_worktree: useWorktree });
    get().upsertAgent(agent);
    return agent;
  }
  const p = get().projects.find((x) => x.id === projectId);
  const agent: Agent = {
    id: mockId("agt"),
    type: "claude_code",
    project_id: projectId,
    task_id: null,
    model: "claude-opus",
    process_id: 50000 + Math.floor(Math.random() * 9000),
    working_directory: p?.path ?? "",
    status: "RUNNING",
    task: prompt,
    started_at: new Date().toISOString(),
    finished_at: null,
    git_branch: p?.git?.branch ?? null,
    worktree_path: null,
    exit_code: null,
    summary: null,
  };
  registerMockAgent(agent);
  return agent;
}

export async function stopAgent(id: string): Promise<void> {
  if (isLive()) {
    get().upsertAgent(await api.stopAgent(id));
    return;
  }
  get().appendOutput(id, "\r\n\u001b[33m■ Stopped by user\u001b[0m\r\n");
  get().upsertAgent({ id, status: "STOPPED", finished_at: new Date().toISOString(), exit_code: 130 });
  const a = get().agents.find((x) => x.id === id);
  emitMockEvent({ type: "agent.status", project_id: a?.project_id ?? null, agent_id: id, data: { status: "STOPPED" } });
}

export async function restartAgent(id: string): Promise<Agent | null> {
  if (isLive()) {
    const agent = await api.restartAgent(id);
    get().upsertAgent(agent);
    return agent;
  }
  const a = get().agents.find((x) => x.id === id);
  if (!a) return null;
  get().appendOutput(id, "\r\n\u001b[36m↻ Restarting…\u001b[0m\r\n");
  const next = { ...a, status: "RUNNING" as const, started_at: new Date().toISOString(), finished_at: null, exit_code: null };
  get().upsertAgent(next);
  return next;
}

export async function sendAgentInput(id: string, text: string): Promise<void> {
  if (isLive()) {
    await api.sendInput(id, text);
    return;
  }
  mockEcho(id, text);
}

export async function fetchDiff(id: string): Promise<string> {
  if (isLive()) return (await api.agentDiff(id)).diff;
  await new Promise((r) => setTimeout(r, 250));
  return MOCK_DIFF;
}

/** Load backlog for the terminal. Mock agents are seeded by the simulator. */
export async function loadAgentOutput(id: string): Promise<void> {
  if (!isLive()) return;
  try {
    const { chunks, next } = await api.agentOutput(id, 0);
    // The server keeps a ring buffer, so the first returned chunk is seq `next - chunks.length`.
    get().setOutputBacklog(id, chunks, Math.max(0, next - chunks.length));
  } catch {
    get().setOutputBacklog(id, [], 0);
  }
}

export async function loadProjectDetail(id: string): Promise<ProjectDetail | null> {
  if (isLive()) {
    const detail = await api.project(id);
    get().upsertProject(detail.project);
    for (const a of detail.agents) get().upsertAgent(a);
    for (const t of detail.tasks) get().upsertTask(t);
    return detail;
  }
  const s = get();
  const project = s.projects.find((p) => p.id === id);
  if (!project) return null;
  return {
    project,
    agents: s.agents.filter((a) => a.project_id === id),
    tasks: s.tasks.filter((t) => t.project_id === id),
    activity: s.events.filter((e) => e.project_id === id),
  };
}

export async function refreshModels(): Promise<void> {
  if (!isLive()) return;
  const [models, usage] = await Promise.allSettled([api.models(), api.claudeUsage()]);
  if (models.status === "fulfilled") get().set({ models: models.value });
  if (usage.status === "fulfilled") get().set({ usage: usage.value });
}

export const activeAgentsFor = (projectId: string) =>
  get().agents.filter((a) => a.project_id === projectId && isAgentActive(a));
