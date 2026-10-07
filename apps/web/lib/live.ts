"use client";

// Connection manager: probe the orchestrator, hydrate via REST, stream via WebSocket.
// If the backend is unreachable, hydrate with mock data and run a small simulator,
// probing periodically so we switch to live as soon as the backend comes up.

import { api } from "./api";
import { RECONNECT_PROBE_MS, WS_URL } from "./config";
import { mockActivity, mockAgents, mockChat, mockId, mockModels, mockProjects, mockScript, mockTasks, mockUsage } from "./mock";
import { notifyUsageWarning } from "./notify";
import { applyEvent, isAgentActive, useStore } from "./store";
import type { Agent, HelloMessage, TanayEvent } from "./types";

let ws: WebSocket | null = null;
let probeTimer: ReturnType<typeof setInterval> | null = null;
let simTimer: ReturnType<typeof setInterval> | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let reconnectAttempts = 0;
let started = 0;
const refreshTimers: Partial<Record<"projects" | "agents" | "tasks", ReturnType<typeof setTimeout>>> = {};

const get = () => useStore.getState();

export function startConnection(): () => void {
  started++;
  if (started === 1) void boot();
  return () => {
    started--;
    if (started === 0) teardown();
  };
}

function teardown() {
  ws?.close();
  ws = null;
  if (probeTimer) clearInterval(probeTimer);
  if (simTimer) clearInterval(simTimer);
  if (reconnectTimer) clearTimeout(reconnectTimer);
  probeTimer = simTimer = reconnectTimer = null;
}

async function boot() {
  try {
    const health = await api.health();
    get().set({ health });
    await goLive();
  } catch {
    goMock();
  }
}

async function goLive() {
  stopSim();
  if (probeTimer) clearInterval(probeTimer);
  probeTimer = null;

  const [projects, agents, tasks, usage, activity, chat, models] = await Promise.allSettled([
    api.projects(),
    api.agents(),
    api.tasks(),
    api.claudeUsage(),
    api.activity(100),
    api.chatHistory(),
    api.models(),
  ]);
  if (projects.status === "rejected") throw projects.reason;

  const val = <T,>(r: PromiseSettledResult<T>, fallback: T) => (r.status === "fulfilled" ? r.value : fallback);
  get().set({
    mode: "live",
    projects: projects.value,
    agents: val(agents, []),
    tasks: val(tasks, []),
    usage: val(usage, null),
    events: [...val(activity, [])].sort((a, b) => (a.ts < b.ts ? 1 : -1)),
    chat: [...val(chat, [])].sort((a, b) => (a.created_at < b.created_at ? -1 : 1)),
    models: val(models, []),
    outputs: {},
  });
  openSocket();
}

function openSocket() {
  ws?.close();
  const sock = new WebSocket(WS_URL);
  ws = sock;
  sock.onopen = () => {
    reconnectAttempts = 0;
    get().set({ wsConnected: true });
  };
  sock.onmessage = (msg) => {
    let parsed: TanayEvent | HelloMessage;
    try {
      parsed = JSON.parse(msg.data);
    } catch {
      return;
    }
    if (parsed.type === "hello") {
      const { projects, agents, usage } = (parsed as HelloMessage).data;
      get().set({ projects, agents, ...(usage ? { usage } : {}) });
      return;
    }
    handleEvent(parsed as TanayEvent);
  };
  sock.onclose = () => {
    if (ws !== sock) return;
    get().set({ wsConnected: false });
    ws = null;
    if (get().mode !== "live" || started === 0) return;
    scheduleReconnect();
  };
}

function scheduleReconnect() {
  reconnectAttempts++;
  const delay = Math.min(10_000, 500 * 2 ** reconnectAttempts);
  reconnectTimer = setTimeout(async () => {
    try {
      await api.health();
      if (reconnectAttempts > 1) await goLive(); // resync after a real outage
      else openSocket();
    } catch {
      if (reconnectAttempts >= 3) goMock();
      else scheduleReconnect();
    }
  }, delay);
}

function handleEvent(e: TanayEvent) {
  const { stale } = applyEvent(e);
  if (e.type === "usage.warning") notifyUsageWarning(e.data ?? {});
  if (get().mode === "live") stale.forEach(scheduleRefresh);
}

function scheduleRefresh(kind: "projects" | "agents" | "tasks") {
  if (refreshTimers[kind]) return;
  refreshTimers[kind] = setTimeout(async () => {
    refreshTimers[kind] = undefined;
    try {
      if (kind === "projects") get().set({ projects: await api.projects() });
      if (kind === "agents") get().set({ agents: await api.agents() });
      if (kind === "tasks") get().set({ tasks: await api.tasks() });
    } catch {
      /* next event will retry */
    }
  }, 600);
}

/* ------------------------------ mock mode ------------------------------ */

const scripts = new Map<string, { lines: string[]; pos: number; seq: number }>();

function goMock() {
  if (get().mode === "mock") return;
  reconnectAttempts = 0;
  const now = Date.now();
  const agents = mockAgents(now);
  get().set({
    mode: "mock",
    wsConnected: false,
    projects: mockProjects(now),
    agents,
    tasks: mockTasks(now),
    usage: mockUsage(now),
    events: mockActivity(now),
    chat: mockChat(now),
    models: mockModels(),
    outputs: {},
  });
  scripts.clear();
  for (const a of agents) seedOutput(a);
  startSim();
  if (!probeTimer) {
    probeTimer = setInterval(async () => {
      try {
        const health = await api.health();
        get().set({ health });
        await goLive();
      } catch {
        /* still offline */
      }
    }, RECONNECT_PROBE_MS);
  }
}

function seedOutput(a: Agent) {
  const lines = mockScript(a.task);
  const pre = isAgentActive(a) ? 6 : lines.length;
  const chunks = lines.slice(0, pre);
  if (a.status === "COMPLETED") chunks.push(`\r\n\u001b[32m✓ Done.\u001b[0m ${a.summary ?? ""}\r\n`);
  if (a.status === "FAILED") chunks.push(`\r\n\u001b[31m✗ Exited with code ${a.exit_code ?? 1}\u001b[0m ${a.summary ?? ""}\r\n`);
  get().setOutputBacklog(a.id, chunks);
  scripts.set(a.id, { lines, pos: pre, seq: chunks.length });
}

/** Register a mock agent created from chat / Start Agent. */
export function registerMockAgent(a: Agent) {
  get().upsertAgent(a);
  scripts.set(a.id, { lines: mockScript(a.task), pos: 0, seq: 0 });
  get().setOutputBacklog(a.id, []);
  emit({ type: "agent.started", project_id: a.project_id, agent_id: a.id, data: { task: a.task } });
}

export function mockEcho(agentId: string, text: string) {
  const s = scripts.get(agentId);
  const seq = s ? s.seq++ : undefined;
  get().appendOutput(agentId, `\u001b[36m› ${text}\u001b[0m\r\n`, seq);
}

function emit(partial: Omit<TanayEvent, "id" | "ts" | "task_id"> & { task_id?: string | null }) {
  handleEvent({ id: mockId("evt"), ts: new Date().toISOString(), task_id: null, ...partial });
}

function startSim() {
  stopSim();
  let tick = 0;
  simTimer = setInterval(() => {
    tick++;
    for (const a of get().agents) {
      if (a.status !== "RUNNING") continue;
      const s = scripts.get(a.id);
      if (!s) continue;
      if (Math.random() < 0.35) continue; // jitter so output feels organic
      const n = s.lines.length;
      const line = s.pos < n ? s.lines[s.pos] : s.lines[1 + ((s.pos - 1) % (n - 1))]; // never repeat the banner
      s.pos++;
      emit({ type: "agent.output", project_id: a.project_id, agent_id: a.id, data: { chunk: line, seq: s.seq++ } });
      // agents started from chat finish after a while
      if (a.id.startsWith("agt_") && !a.id.match(/^agt_(pan|rac|tos|rov)01$/) && s.pos > 28) {
        emit({ type: "agent.output", project_id: a.project_id, agent_id: a.id, data: { chunk: "\r\n\u001b[32m✓ Done.\u001b[0m Changes ready for review.\r\n", seq: s.seq++ } });
        emit({ type: "agent.completed", project_id: a.project_id, agent_id: a.id, data: { status: "COMPLETED", exit_code: 0 } });
      }
    }
    if (tick % 40 === 0) {
      emit({ type: "model.request", project_id: null, agent_id: null, data: { provider: "ollama", model: "qwen3:8b", kind: "route" } });
    }
  }, 650);
}

function stopSim() {
  if (simTimer) clearInterval(simTimer);
  simTimer = null;
}

export { emit as emitMockEvent };
