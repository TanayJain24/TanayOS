"use client";

// Connection manager: probe the orchestrator, hydrate via REST, stream via WebSocket.
// If the backend is unreachable, hydrate with mock data and run a small simulator,
// probing periodically so we switch to live as soon as the backend comes up.

import { api } from "./api";
import { RECONNECT_PROBE_MS, WS_URL } from "./config";
import {
  MOCK_CHECK_OUTPUT,
  mockActivity,
  mockAgents,
  mockChat,
  mockId,
  mockModels,
  mockProjects,
  mockScript,
  mockShipConfigs,
  mockShipStates,
  mockShipSteps,
  mockTasks,
  mockUsage,
} from "./mock";
import { notifyShipStage, notifyUsageWarning } from "./notify";
import { applyEvent, isAgentActive, useStore } from "./store";
import type { Agent, HelloMessage, Project, ShipConfig, ShipState, ShipStep, TanayEvent } from "./types";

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
    ships: {},
    shipConfigs: {},
    devServers: {},
  });
  openSocket();
  void hydrateShips(projects.value);
}

/** There's no list endpoint for ship state, so ask each project (cheap; 404 = no ship workflow). */
async function hydrateShips(projects: Project[]) {
  await Promise.allSettled(
    projects.map(async (p) => {
      const ship = await api.ship(p.id);
      if (ship && typeof ship === "object" && "stage" in ship) get().upsertShip(ship);
    }),
  );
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
      const { projects, agents, usage, ship } = (parsed as HelloMessage).data;
      get().set({ projects, agents, ...(usage ? { usage } : {}) });
      if (ship) Object.values(ship).forEach((s) => get().upsertShip(s));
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
  const shipId = e.type === "ship.updated" ? ((e.data as Partial<ShipState>)?.project_id ?? e.project_id) : null;
  const prevStage = shipId ? get().ships[shipId]?.stage : undefined;
  const { stale } = applyEvent(e);
  if (e.type === "usage.warning") notifyUsageWarning(e.data ?? {});
  if (shipId) {
    const next = get().ships[shipId];
    if (next && next.stage !== prevStage) {
      notifyShipStage(next, get().projects.find((p) => p.id === shipId)?.name ?? shipId, get().shipConfigs[shipId]);
      if (next.stage === "ready_to_push" && get().mode === "live") void refreshDevServer(shipId);
    }
  }
  if (get().mode === "mock" && (e.type === "agent.completed" || e.type === "agent.failed")) mockShipAgentDone(e);
  if (get().mode === "live") stale.forEach(scheduleRefresh);
}

async function refreshDevServer(projectId: string) {
  try {
    get().setDevServer(projectId, await api.devServer(projectId));
  } catch {
    /* optional */
  }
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
    ships: mockShipStates(now),
    shipConfigs: mockShipConfigs(),
    devServers: { pantheon: { running: false, url: null, pid: null, managed: false } },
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
  if (a.project_id) mockShipAgentStarted(a);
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
  // Let the seeded Pantheon agent finish after a bit so the ship pipeline can be seen walking through its stages.
  later(16_000, () => {
    const a = get().agents.find((x) => x.id === "agt_pan01");
    if (a?.status !== "RUNNING") return;
    const s = scripts.get(a.id);
    emit({ type: "agent.output", project_id: a.project_id, agent_id: a.id, data: { chunk: "\r\n\u001b[32m✓ Done.\u001b[0m Committed on staging. Not pushed.\r\n", seq: s ? s.seq++ : undefined } });
    get().upsertAgent({ id: a.id, status: "COMPLETED", finished_at: new Date().toISOString(), exit_code: 0, summary: "Timed rebuttal drill mode added and committed on staging." });
    emit({ type: "agent.completed", project_id: a.project_id, agent_id: a.id, data: { status: "COMPLETED", exit_code: 0, summary: "Timed rebuttal drill mode committed on staging" } });
  });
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
  shipTimers.forEach(clearTimeout);
  shipTimers.clear();
}

/* ---------------------------- mock ship workflow ---------------------------- */

const shipTimers = new Set<ReturnType<typeof setTimeout>>();

function later(ms: number, fn: () => void) {
  const t = setTimeout(() => {
    shipTimers.delete(t);
    if (get().mode === "mock") fn();
  }, ms);
  shipTimers.add(t);
}

function patchShip(projectId: string, fn: (s: ShipState) => void) {
  const cur = get().ships[projectId];
  if (!cur) return;
  const next: ShipState = { ...cur, steps: cur.steps.map((x) => ({ ...x })), queue: [...cur.queue] };
  fn(next);
  next.updated_at = new Date().toISOString();
  emit({ type: "ship.updated", project_id: projectId, agent_id: next.agent_id, data: next as unknown as Record<string, unknown> });
}

function setStep(s: ShipState, name: string, status: ShipStep["status"], detail?: string) {
  const step = s.steps.find((x) => x.name === name);
  if (!step) return;
  const ts = new Date().toISOString();
  if (status === "running") {
    step.started_at = ts;
    step.finished_at = null;
  } else if (status !== "pending") step.finished_at = ts;
  else step.started_at = step.finished_at = null;
  step.status = status;
  if (detail !== undefined) step.detail = detail;
}

function mockShipAgentStarted(a: Agent) {
  const config = get().shipConfigs[a.project_id!];
  if (!config || config.use_worktree) return;
  patchShip(a.project_id!, (s) => {
    s.stage = "agent_running";
    s.agent_id = a.id;
    s.task_id = a.task_id;
    s.steps = mockShipSteps(config, Date.now());
    s.can_push = false;
    s.can_promote = false;
  });
}

function mockShipAgentDone(e: TanayEvent) {
  const pid = e.project_id;
  const ship = pid ? get().ships[pid] : undefined;
  if (!pid || !ship || ship.agent_id !== e.agent_id || ship.stage !== "agent_running") return;
  if (e.type === "agent.failed") {
    patchShip(pid, (s) => {
      setStep(s, "agent", "failed", "Agent exited with an error.");
      s.stage = "failed";
    });
    return;
  }
  patchShip(pid, (s) => {
    setStep(s, "agent", "ok", String((e.data as Record<string, unknown>)?.summary ?? "Agent finished."));
    if (get().shipConfigs[pid]?.push_command) s.commits_ahead += 1;
  });
  mockRunChecks(pid);
}

/** Walk checks → dev server → ready_to_push. */
export function mockRunChecks(pid: string) {
  const config = get().shipConfigs[pid];
  if (!config) return;
  patchShip(pid, (s) => {
    s.stage = "checking";
    s.can_push = false;
    for (const c of config.checks) setStep(s, c, "pending", "");
    setStep(s, "dev server", "pending", "");
    if (config.checks[0]) setStep(s, config.checks[0], "running", `$ ${config.checks[0]}`);
  });
  let t = 0;
  config.checks.forEach((c, i) => {
    t += 1600 + Math.random() * 900;
    later(t, () =>
      patchShip(pid, (s) => {
        setStep(s, c, "ok", `$ ${c}\n${MOCK_CHECK_OUTPUT[c] ?? "ok"}`);
        const nxt = config.checks[i + 1];
        if (nxt) setStep(s, nxt, "running", `$ ${nxt}`);
        else if (config.open_local_after) {
          s.stage = "starting_server";
          setStep(s, "dev server", "running", "$ npm run dev\nwaiting for http://localhost:3000 …");
        } else finishChecks(s, config);
      }),
    );
  });
  if (!config.checks.length && !config.open_local_after) {
    patchShip(pid, (s) => finishChecks(s, config));
    return;
  }
  if (!config.open_local_after) return;
  later(t + 1500, () => {
    const url = "http://localhost:3000";
    get().setDevServer(pid, { running: true, url, pid: 51234, managed: true });
    patchShip(pid, (s) => {
      setStep(s, "dev server", "ok", `$ npm run dev\n▲ Next.js ready on ${url}\n$ open ${url}`);
      s.local_url = url;
      finishChecks(s, config);
    });
  });
}

function finishChecks(s: ShipState, config: ShipConfig) {
  if (config.push_command) {
    s.stage = "ready_to_push";
    s.can_push = s.commits_ahead > 0;
  } else s.stage = "idle"; // nothing to push (e.g. not a git repo)
}

export function mockShipPush(pid: string): Promise<void> {
  const config = get().shipConfigs[pid];
  patchShip(pid, (s) => {
    s.stage = "pushing";
    s.can_push = false;
    setStep(s, "push", "running", `$ ${config?.push_command ?? "git push"}`);
  });
  return new Promise((resolve) =>
    later(1400, () => {
      patchShip(pid, (s) => {
        setStep(s, "push", "ok", `$ ${config?.push_command ?? "git push"}\nTo github.com:you/${pid}.git\n   3f1a9c2..8be04d7  ${config?.branch ?? "HEAD"} -> ${config?.branch ?? "main"}`);
        s.stage = "pushed";
        s.commits_ahead = 0;
        s.can_promote = !!config?.promote_command;
      });
      resolve();
    }),
  );
}

export function mockShipPromote(pid: string): Promise<void> {
  const config = get().shipConfigs[pid];
  patchShip(pid, (s) => {
    s.stage = "promoting";
    s.can_promote = false;
    setStep(s, "promote", "running", `$ ${config?.promote_command ?? "git push"}`);
  });
  return new Promise((resolve) =>
    later(1600, () => {
      patchShip(pid, (s) => {
        setStep(s, "promote", "ok", `$ ${config?.promote_command ?? "git push"}\nTo github.com:you/${pid}.git\n   5d2e7a0..8be04d7  origin/staging -> main`);
        s.stage = "promoted";
      });
      resolve();
    }),
  );
}

export { emit as emitMockEvent };
