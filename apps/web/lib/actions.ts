"use client";

// User actions. Each one talks to the orchestrator in live mode and degrades to
// mock behaviour when the backend is offline.

import { api, type ProjectDetail, type QueuedStart } from "./api";
import { emitMockEvent, mockEcho, mockRunChecks, mockShipPromote, mockShipPush, registerMockAgent } from "./live";
import { MOCK_DIFF, mockId, mockReply } from "./mock";
import { isAgentActive, useStore } from "./store";
import type { Agent, ChatAttachment, ChatMessage, ShipState } from "./types";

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

export async function startAgent(projectId: string, prompt: string, useWorktree = false): Promise<Agent | QueuedStart> {
  if (isLive()) {
    const res = await api.startAgent({ project_id: projectId, prompt, use_worktree: useWorktree });
    if ("queued" in res && res.queued) {
      if (res.ship) get().upsertShip(res.ship);
      return res;
    }
    const agent = res as Agent;
    get().upsertAgent(agent);
    return agent;
  }
  const p = get().projects.find((x) => x.id === projectId);
  const ship = get().ships[projectId];
  if (ship && !useWorktree && ["queued", "agent_running", "checking", "starting_server"].includes(ship.stage)) {
    const next = { ...ship, queue: [...ship.queue, prompt], updated_at: new Date().toISOString() };
    emitMockEvent({ type: "ship.updated", project_id: projectId, agent_id: ship.agent_id, data: next as unknown as Record<string, unknown> });
    return { queued: true, position: next.queue.length, task_id: null, ship: next };
  }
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
    const shipConfig = detail.ship_config ?? detail.config?.ship ?? null;
    if (shipConfig) get().setShipConfig(id, shipConfig);
    if (detail.ship) get().upsertShip(detail.ship);
    else if (detail.ship === undefined) void loadShip(id);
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

/* ------------------------------ ship workflow ------------------------------ */

export async function loadShip(id: string): Promise<void> {
  if (!isLive()) return;
  try {
    get().upsertShip(await api.ship(id));
  } catch {
    /* project has no ship workflow */
  }
}

export async function rerunShipChecks(id: string): Promise<void> {
  if (isLive()) {
    get().upsertShip(await api.shipChecks(id));
    return;
  }
  mockRunChecks(id);
}

/** HTTP 200 doesn't mean git succeeded: a failed `git push` comes back as a failed step. */
function throwIfStepFailed(state: ShipState | undefined, step: "push" | "promote") {
  const s = state?.steps.find((x) => x.name === step);
  if (s?.status === "failed") throw new Error(s.detail.trim().split("\n").slice(-4).join("\n") || `${step} failed`);
}

/** Only ever called from the user's click on Confirm in the push dialog. */
export async function pushShip(id: string): Promise<void> {
  if (isLive()) {
    const state = await api.shipPush(id);
    get().upsertShip(state);
    throwIfStepFailed(state, "push");
    return;
  }
  await mockShipPush(id);
  throwIfStepFailed(get().ships[id], "push");
}

/** Only ever called from the user's click on Confirm (with "verified staging" ticked) in the promote dialog. */
export async function promoteShip(id: string): Promise<void> {
  if (isLive()) {
    const state = await api.shipPromote(id);
    get().upsertShip(state);
    throwIfStepFailed(state, "promote");
    return;
  }
  await mockShipPromote(id);
  throwIfStepFailed(get().ships[id], "promote");
}

/** Verify-checklist toggle: optimistic, reverted if the server refuses. */
export async function checkReportItem(id: string, section: "fixed" | "not_fixed", index: number, checked: boolean): Promise<void> {
  get().setReportChecked(id, section, index, checked);
  if (!isLive()) return;
  try {
    const state = await api.shipReportCheck(id, { section, index, checked });
    if (state && typeof state === "object" && "stage" in state) get().upsertShip(state);
  } catch (err) {
    get().setReportChecked(id, section, index, !checked);
    throw err;
  }
}

export async function loadDevServer(id: string): Promise<void> {
  if (!isLive()) return;
  try {
    get().setDevServer(id, await api.devServer(id));
  } catch {
    /* no dev command configured */
  }
}

export async function setDevServerRunning(id: string, running: boolean): Promise<void> {
  if (isLive()) {
    const res = running ? await api.devServerStart(id) : await api.devServerStop(id);
    // start/stop responses may omit `managed`; only a TanayOS-started server is managed
    get().setDevServer(id, { ...res, managed: res.managed ?? running });
    return;
  }
  await new Promise((r) => setTimeout(r, running ? 900 : 300));
  get().setDevServer(id, running ? { running: true, url: "http://localhost:3000", pid: 51234, managed: true } : { running: false, url: null, pid: null, managed: false });
}
