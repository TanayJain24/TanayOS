"use client";

// Connection manager: probe the orchestrator, hydrate via REST, stream via WebSocket.
// If the backend is unreachable we go "offline": the last real data stays on screen (marked stale),
// nothing is faked, and we reconnect with a short backoff (≤5s), re-hydrating everything when it's back.
// Mock data is a demo mode that is only ever used on explicit opt-in (see mockEnabled()).

import { api } from "./api";
import { WS_URL, mockEnabled, reconnectDelay } from "./config";
import {
  MOCK_CHECK_OUTPUT,
  type MockScenario,
  emptyProgress,
  mockActivity,
  mockAgents,
  mockChat,
  mockConversations,
  mockId,
  mockModels,
  mockProjects,
  mockScenarioFor,
  mockScript,
  mockShipConfigs,
  mockShipStates,
  mockShipSteps,
  mockTasks,
  mockUsage,
} from "./mock";
import { notifyShipStage, notifyUsageWarning } from "./notify";
import { applyEvent, isAgentActive, useStore } from "./store";
import type {
  Agent,
  AgentProgress,
  ChatHistoryPage,
  ChatMessage,
  Conversation,
  HelloMessage,
  Project,
  ShipConfig,
  ShipState,
  ShipStep,
  TanayEvent,
  Topic,
} from "./types";

/** Messages per history page (keep in sync with lib/actions CHAT_PAGE; not imported to avoid a cycle). */
const CHAT_PAGE = 50;

let ws: WebSocket | null = null;
let simTimer: ReturnType<typeof setInterval> | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
/** WebSocket reconnect attempts while live. */
let reconnectAttempts = 0;
/** Consecutive failed attempts to reach the backend while offline. */
let offlineAttempts = 0;
let connecting = false;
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
  const sock = ws;
  ws = null;
  sock?.close();
  if (simTimer) clearInterval(simTimer);
  if (reconnectTimer) clearTimeout(reconnectTimer);
  simTimer = reconnectTimer = null;
}

async function boot() {
  if (mockEnabled()) {
    goMock();
    return;
  }
  await connect();
}

/** One attempt to reach the backend: live on success, offline (with a scheduled retry) on failure. */
async function connect() {
  if (connecting || started === 0) return;
  connecting = true;
  try {
    const health = await api.health();
    get().set({ health });
    await goLive();
  } catch {
    goOffline();
  } finally {
    connecting = false;
  }
}

/** Backend unreachable: keep the last real data, mark it stale, retry with backoff (1s, 2s, 4s, 5s, 5s…). */
function goOffline() {
  if (started === 0 || get().mode === "mock") return;
  const sock = ws;
  ws = null;
  sock?.close();
  if (reconnectTimer) clearTimeout(reconnectTimer);
  offlineAttempts++;
  const delay = reconnectDelay(offlineAttempts);
  const wasLive = get().mode === "live";
  get().set({
    mode: "offline",
    wsConnected: false,
    chatPending: false,
    retryAt: Date.now() + delay,
    ...(wasLive ? { lastLiveAt: Date.now() } : {}),
  });
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    void connect();
  }, delay);
}

/** "Retry now" from the offline banner. */
export function retryNow() {
  if (get().mode !== "offline") return;
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = null;
  offlineAttempts = 0;
  get().set({ retryAt: null });
  void connect();
}

async function goLive() {
  stopSim();

  const [projects, agents, tasks, usage, activity, conversations, models, topics] = await Promise.allSettled([
    api.projects(),
    api.agents(),
    api.tasks(),
    api.claudeUsage(),
    api.activity(100),
    api.conversations(),
    api.models(),
    api.topics(),
  ]);
  if (projects.status === "rejected") throw projects.reason;

  const val = <T,>(r: PromiseSettledResult<T>, fallback: T) => (r.status === "fulfilled" ? r.value : fallback);
  const convs = sortConversations(val(conversations, []));
  const allTopics = val(topics, []);
  // one chat per topic: topic → its canonical conversation (older servers don't send conversation_id)
  const topicChats = topicChatMap(allTopics);
  const known = (id: string) => convs.some((c) => c.id === id) || Object.values(topicChats).includes(id);
  // Older server without /conversations: everything lives in "default".
  const remembered = get().activeConversation ?? lastConversation();
  const newestTopicChat = () => {
    const ids = new Set(Object.values(topicChats));
    return (ids.size ? convs.find((c) => ids.has(c.id) && c.message_count) : convs[0])?.id ?? topicChats.general ?? convs[0]?.id ?? null;
  };
  const active = conversations.status === "rejected" ? "default" : remembered && known(remembered) ? remembered : newestTopicChat();
  const page = active ? await api.chatPage(active, { limit: CHAT_PAGE }).catch(() => ({ messages: [] as ChatMessage[], has_more: false })) : null;
  offlineAttempts = 0;
  reconnectAttempts = 0;
  get().set({
    mode: "live",
    retryAt: null,
    lastLiveAt: Date.now(),
    projects: projects.value,
    agents: val(agents, []),
    tasks: val(tasks, []),
    usage: val(usage, null),
    events: [...val(activity, [])].sort((a, b) => (a.ts < b.ts ? 1 : -1)),
    chat: page?.messages ?? [],
    chatHasMore: page?.has_more ?? false,
    chatLoadingOlder: false,
    conversations: convs,
    activeConversation: active,
    topicChats,
    draftTopic: null,
    unread: {},
    // older server without /topics: no custom topics, every chat sits in its project / general topic
    topics: allTopics.filter((t) => t.kind === "custom"),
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
  const old = ws;
  ws = null;
  old?.close();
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

/** The socket dropped while live: reopen it if the API still answers, otherwise go offline. */
function scheduleReconnect() {
  reconnectAttempts++;
  const delay = Math.min(5_000, 500 * 2 ** (reconnectAttempts - 1));
  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(async () => {
    reconnectTimer = null;
    try {
      await api.health();
    } catch {
      goOffline();
      return;
    }
    try {
      if (reconnectAttempts > 1) await goLive(); // resync after a real outage
      else openSocket();
    } catch {
      goOffline();
    }
  }, delay);
}

/* ------------------------------ conversations ------------------------------ */

const LAST_CONVERSATION_KEY = "tanayos.conversation";

export function rememberConversation(id: string | null) {
  try {
    if (id) localStorage.setItem(LAST_CONVERSATION_KEY, id);
    else localStorage.removeItem(LAST_CONVERSATION_KEY);
  } catch {
    /* storage unavailable */
  }
}

function lastConversation(): string | null {
  try {
    return localStorage.getItem(LAST_CONVERSATION_KEY);
  } catch {
    return null;
  }
}

const sortConversations = (list: Conversation[]) => [...list].sort((a, b) => (a.updated_at < b.updated_at ? 1 : -1));

let convTimer: ReturnType<typeof setTimeout> | null = null;
/** topic id → conversation_id from GET /topics (empty on older servers). */
function topicChatMap(topics: Topic[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const t of topics) if (t.conversation_id) out[t.id] = t.conversation_id;
  return out;
}

/** Re-read the custom topics (after creating / renaming / deleting one) and each topic's chat. */
export async function refreshTopics(): Promise<void> {
  if (get().mode !== "live") return;
  try {
    const list = await api.topics();
    get().set({ topics: list.filter((t) => t.kind === "custom"), topicChats: { ...get().topicChats, ...topicChatMap(list) } });
  } catch {
    /* older server */
  }
}

/** Re-read the conversation list (titles are set server-side from the first message). Debounced. */
export function refreshConversations(): Promise<void> {
  if (get().mode !== "live") return Promise.resolve();
  if (convTimer) clearTimeout(convTimer);
  return new Promise((resolve) => {
    convTimer = setTimeout(async () => {
      convTimer = null;
      try {
        const list = await api.conversations();
        // keep a just-created conversation that the server hasn't listed yet
        const active = get().activeConversation;
        const local = get().conversations.find((c) => c.id === active && !list.some((x) => x.id === c.id));
        get().set({ conversations: sortConversations(local ? [local, ...list] : list) });
      } catch {
        /* older server */
      }
      resolve();
    }, 400);
  });
}

function routeChatMessage(e: TanayEvent) {
  const m = e.data as unknown as ChatMessage | undefined;
  if (!m?.conversation_id) return;
  if (get().mode === "live") {
    if (!get().conversations.some((c) => c.id === m.conversation_id)) void refreshConversations();
    return;
  }
  // mock: keep messages for conversations that aren't open
  if (m.conversation_id !== get().activeConversation) {
    const list = mockChats.get(m.conversation_id) ?? [];
    if (!list.some((x) => x.id === m.id)) mockChats.set(m.conversation_id, [...list, m]);
  }
}

function handleEvent(e: TanayEvent) {
  if (e.type === "chat.message") routeChatMessage(e);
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
  if (e.project_id && get().mode === "live" && ["server.started", "server.stopped", "devserver.status"].includes(e.type)) {
    // a dev server started / stopped / became ready: refresh its status (debounced per project)
    const pid = e.project_id;
    clearTimeout(devRefresh.get(pid));
    devRefresh.set(pid, setTimeout(() => void refreshDevServer(pid), 300));
  }
  if (get().mode === "mock" && (e.type === "agent.completed" || e.type === "agent.failed")) mockShipAgentDone(e);
  if (get().mode === "live") stale.forEach(scheduleRefresh);
}

const devRefresh = new Map<string, ReturnType<typeof setTimeout>>();

export async function refreshDevServer(projectId: string) {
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
/** agent id → scripted run (plan, subagents, report) */
const scenarios = new Map<string, MockScenario>();

/** Demo data. Only reached when mock mode was explicitly enabled (?mock=1 or NEXT_PUBLIC_TANAYOS_MOCK=1). */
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
    ...mockChatState(now),
    models: mockModels(),
    outputs: {},
    ships: mockShipStates(now),
    shipConfigs: mockShipConfigs(),
    devServers: {
      pantheon: { running: true, url: "http://localhost:3000", pid: 51234, managed: true, state: "running", started_at: now / 1000 - 2 * 3600 },
      "racing-ai": { running: false, url: "http://localhost:8000", pid: null, managed: false, state: "stopped" },
    },
  });
  scripts.clear();
  scenarios.clear();
  for (const a of agents) {
    if (isAgentActive(a) && !a.progress) {
      scenarios.set(a.id, mockScenarioFor(a.project_id, a.task));
      get().upsertAgent({ id: a.id, progress: emptyProgress() });
    }
    seedOutput(a);
  }
  startSim();
  for (const a of agents) if (scenarios.has(a.id)) runScenario(a);
}

function seedOutput(a: Agent) {
  const lines = scenarios.get(a.id)?.script ?? mockScript(a.task);
  const pre = isAgentActive(a) ? 2 : lines.length;
  const chunks = lines.slice(0, pre);
  if (a.status === "COMPLETED") chunks.push(`\r\n\u001b[32m✓ Done.\u001b[0m ${a.summary ?? ""}\r\n`);
  if (a.status === "FAILED") chunks.push(`\r\n\u001b[31m✗ Exited with code ${a.exit_code ?? 1}\u001b[0m ${a.summary ?? ""}\r\n`);
  get().setOutputBacklog(a.id, chunks);
  scripts.set(a.id, { lines, pos: pre, seq: chunks.length });
}

/* ------------------------------ mock conversations ------------------------------ */

/** conversation id → messages (the open conversation's live copy is the store's `chat`). */
const mockChats = new Map<string, ChatMessage[]>();
/** agent id → conversation it was started from (its reports go back there). */
const agentConversation = new Map<string, string>();

function mockChatState(now: number) {
  mockChats.clear();
  agentConversation.clear();
  const { conversations, messages, agentConversations, topics } = mockConversations(now, mockChat(now));
  for (const [id, list] of Object.entries(messages)) mockChats.set(id, list);
  for (const [agent, conv] of Object.entries(agentConversations)) agentConversation.set(agent, conv);
  const sorted = sortConversations(conversations);
  const remembered = lastConversation();
  const active = remembered && conversations.some((c) => c.id === remembered) ? remembered : (sorted[0]?.id ?? null);
  const page = active ? mockHistoryPage(active, null, CHAT_PAGE) : null;
  return {
    conversations: sorted,
    activeConversation: active,
    chat: page?.messages ?? [],
    chatHasMore: page?.has_more ?? false,
    chatLoadingOlder: false,
    topicChats: Object.fromEntries(conversations.map((c) => [c.topic ?? "general", c.id])),
    unread: {},
    topics,
    moveChips: {},
    draftTopic: null,
  };
}

export const mockConversationMessages = (id: string) => [...(mockChats.get(id) ?? [])];
/** Conversation a mock agent was started from (where its questions live). */
export const mockAgentConversation = (agentId: string | null | undefined) => (agentId ? (agentConversation.get(agentId) ?? null) : null);
/**
 * Save the open chat's messages back. The store only holds the loaded pages, so stored messages older than the
 * first loaded one are kept — unless `replace` (Clear chat, or a full list).
 */
export function mockStashConversation(id: string, chat: ChatMessage[], replace = false) {
  if (replace || !chat.length) {
    if (replace) mockChats.set(id, [...chat]);
    return;
  }
  const have = new Set(chat.map((m) => m.id));
  const first = chat[0].created_at;
  const older = (mockChats.get(id) ?? []).filter((m) => !have.has(m.id) && m.created_at < first);
  mockChats.set(id, [...older, ...chat]);
}

/** Mock GET /chat/history?limit&before: the page before `before` (a message id), newest page by default. */
export function mockHistoryPage(id: string, before: string | null, limit: number): ChatHistoryPage {
  const list = [...(mockChats.get(id) ?? [])].sort((a, b) => (a.created_at < b.created_at ? -1 : 1));
  let end = list.length;
  if (before) {
    const i = list.findIndex((m) => m.id === before);
    end = i === -1 ? list.filter((m) => m.created_at < before).length : i;
  }
  const start = Math.max(0, end - limit);
  return { messages: list.slice(start, end), has_more: start > 0 };
}
export const mockDropConversation = (id: string) => void mockChats.delete(id);

/** Mock POST /chat/move: move these messages (wherever they are) into `to`. Stashes the open chat first. */
export function mockMoveMessages(ids: string[], to: string): number {
  const active = get().activeConversation;
  const firstLoaded = get().chat.find((m) => !m.id.startsWith("local_"))?.created_at ?? "";
  const hadMore = get().chatHasMore;
  if (active) mockStashConversation(active, get().chat);
  const moved: ChatMessage[] = [];
  for (const [conv, list] of mockChats) {
    const keep = list.filter((m) => !ids.includes(m.id));
    if (keep.length !== list.length) {
      moved.push(...list.filter((m) => ids.includes(m.id)));
      mockChats.set(conv, keep);
    }
  }
  const dest = [...(mockChats.get(to) ?? []), ...moved.map((m) => ({ ...m, conversation_id: to }))];
  mockChats.set(to, dest.sort((a, b) => (a.created_at < b.created_at ? -1 : 1)));
  // the open chat reflects the move; keep the sidebar counts honest
  get().set({
    // keep the loaded window (the newest pages), not the whole history
    ...(active ? { chat: (mockChats.get(active) ?? []).filter((m) => !hadMore || m.created_at >= firstLoaded) } : {}),
    conversations: get().conversations.map((c) =>
      mockChats.has(c.id) ? { ...c, message_count: mockChats.get(c.id)!.length } : c,
    ),
  });
  return moved.length;
}

/** Register a mock agent created from chat / Start Agent. */
export function registerMockAgent(a: Agent) {
  const conv = get().activeConversation;
  if (conv) agentConversation.set(a.id, conv);
  const sc = mockScenarioFor(a.project_id, a.task);
  scenarios.set(a.id, sc);
  get().upsertAgent({ ...a, progress: emptyProgress() });
  scripts.set(a.id, { lines: sc.script, pos: 0, seq: 0 });
  get().setOutputBacklog(a.id, []);
  emit({ type: "agent.started", project_id: a.project_id, agent_id: a.id, data: { task: a.task } });
  if (a.project_id) mockShipAgentStarted(a);
  runScenario(a);
}

/* ---------------------------- mock agent scenario ---------------------------- */

const isoNow = () => new Date().toISOString();

function mockOut(a: Agent, chunk: string) {
  const s = scripts.get(a.id);
  emit({ type: "agent.output", project_id: a.project_id, agent_id: a.id, data: { chunk, seq: s ? s.seq++ : undefined } });
}

function mockAssistant(a: Agent, content: string) {
  const m: ChatMessage = {
    id: mockId("msg"),
    conversation_id: agentConversation.get(a.id) ?? get().activeConversation ?? "default",
    role: "assistant",
    content,
    created_at: isoNow(),
    route: null,
    provider: "claude_code",
    agent_id: a.id,
    handoff_url: null,
  };
  emit({ type: "chat.message", project_id: a.project_id, agent_id: a.id, data: m as unknown as Record<string, unknown> });
}

/** Walk the scenario: TodoWrite plan advancing, subagents spawning/finishing, then completion. */
function runScenario(a: Agent) {
  const sc = scenarios.get(a.id);
  if (!sc) return;
  const prog: AgentProgress = emptyProgress();
  const total = sc.todos.length;
  const alive = () => get().agents.find((x) => x.id === a.id)?.status === "RUNNING";
  const push = () =>
    emit({
      type: "agent.progress",
      project_id: a.project_id,
      agent_id: a.id,
      data: { ...prog, todos: prog.todos.map((t) => ({ ...t })), subagents: prog.subagents.map((x) => ({ ...x })) } as unknown as Record<string, unknown>,
    });

  sc.todos.forEach((td, i) =>
    later(td.at * 1000, () => {
      if (!alive()) return;
      prog.todos = sc.todos.map((t, j) => ({ content: t.content, status: j < i ? "completed" : j === i ? "in_progress" : "pending" }));
      prog.total = total;
      prog.done = i;
      prog.percent = (i / total) * 100;
      prog.current = td.content;
      prog.tool_calls += 2 + Math.floor(Math.random() * 5);
      mockOut(a, `\r\n\u001b[36m●\u001b[0m \u001b[1m${td.content}\u001b[0m \u001b[2m(${i + 1}/${total})\u001b[0m\r\n`);
      push();
    }),
  );

  sc.subagents.forEach((sa, i) => {
    const id = `toolu_${a.id}_${i}`;
    later(sa.at * 1000, () => {
      if (!alive()) return;
      prog.subagents = [...prog.subagents, { id, description: sa.description, status: "running", started_at: isoNow(), finished_at: null }];
      prog.tool_calls += 1;
      mockOut(a, `  \u001b[35mTask\u001b[0m(${sa.description}) \u001b[2m· subagent started\u001b[0m\r\n`);
      push();
    });
    later((sa.at + sa.dur) * 1000, () => {
      if (!alive()) return;
      prog.subagents = prog.subagents.map((x) => (x.id === id ? { ...x, status: sa.fail ? "failed" : "completed", finished_at: isoNow() } : x));
      mockOut(
        a,
        sa.fail
          ? `  \u001b[31m✗\u001b[0m subagent: ${sa.description} \u001b[2m(gave up — could not reproduce)\u001b[0m\r\n`
          : `  \u001b[32m✓\u001b[0m subagent: ${sa.description}\r\n`,
      );
      push();
    });
  });

  later(sc.doneAt * 1000, () => {
    if (!alive()) return;
    prog.todos = sc.todos.map((t) => ({ content: t.content, status: "completed" }));
    prog.done = prog.total = total;
    prog.percent = 100;
    prog.current = null;
    push();
    mockOut(a, `\r\n\u001b[32m✓ Done.\u001b[0m ${sc.summary}\r\n`);
    get().upsertAgent({ id: a.id, status: "COMPLETED", finished_at: isoNow(), exit_code: 0, summary: sc.summary });
    emit({ type: "agent.completed", project_id: a.project_id, agent_id: a.id, data: { status: "COMPLETED", exit_code: 0, summary: sc.summary } });
    const name = get().projects.find((p) => p.id === a.project_id)?.name ?? a.project_id ?? "project";
    const r = sc.report;
    mockAssistant(
      a,
      `**${name}** — Claude finished. ${r.summary}\n\n` +
        `**${r.fixed.length} fixed** · ${r.not_fixed.length} not fixed. Running checks now — you'll get a **Push** button on the project page when they pass.`,
    );
  });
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
      if (a.id.startsWith("agt_") && !scenarios.has(a.id) && !a.id.match(/^agt_(pan|rac|tos|rov)0\d$/) && s.pos > 28) {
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
    s.report = null;
    s.links = [];
    s.preexisting_changes = scenarios.get(a.id)?.preexisting ?? [];
    s.ready_notice = false;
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
  const sc = e.agent_id ? scenarios.get(e.agent_id) : undefined;
  patchShip(pid, (s) => {
    setStep(s, "agent", "ok", String((e.data as Record<string, unknown>)?.summary ?? "Agent finished."));
    if (get().shipConfigs[pid]?.push_command) s.commits_ahead += sc ? sc.report.commits.length : 1;
    if (sc) {
      s.report = structuredClone(sc.report);
      s.preexisting_changes = sc.preexisting;
    }
  });
  mockRunChecks(pid, true);
}

/** Mock dev servers (the backend reads these from projects/*.yaml). */
const MOCK_DEV: Record<string, { cmd: string; url: string; ready: string }> = {
  "racing-ai": { cmd: "uvicorn app:app --port 8000", url: "http://localhost:8000", ready: "Uvicorn running on" },
};
const mockDev = (pid: string) => MOCK_DEV[pid] ?? { cmd: "npm run dev", url: "http://localhost:3000", ready: "▲ Next.js ready on" };

/** Walk checks → dev server → ready_to_push. `afterAgent` raises the "Task done" notice at the end (never opens a browser). */
export function mockRunChecks(pid: string, afterAgent = false) {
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
          setStep(s, "dev server", "running", `$ ${mockDev(pid).cmd}\nwaiting for ${mockDev(pid).url} …`);
        } else {
          finishChecks(s, config);
          if (afterAgent && s.local_url) s.ready_notice = true;
        }
      }),
    );
  });
  if (!config.checks.length && !config.open_local_after) {
    patchShip(pid, (s) => finishChecks(s, config));
    return;
  }
  if (!config.open_local_after) return;
  const dev = mockDev(pid);
  later(t + 1500, () => {
    const url = dev.url;
    get().setDevServer(pid, { running: true, url, pid: 51234, managed: true });
    patchShip(pid, (s) => {
      setStep(s, "dev server", "ok", `$ ${dev.cmd}\n${dev.ready} ${url}`);
      s.local_url = url;
      finishChecks(s, config);
      if (afterAgent) s.ready_notice = true;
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
        const sc = s.agent_id ? scenarios.get(s.agent_id) : undefined;
        s.links = sc?.links.length ? sc.links : s.local_url ? [{ label: "Local", url: s.local_url }] : [];
      });
      mockPushSummary(pid);
      resolve();
    }),
  );
}

/** The backend posts a push summary into chat; mirror that with a markdown checklist. */
function mockPushSummary(pid: string) {
  const ship = get().ships[pid];
  const agent = get().agents.find((a) => a.id === ship?.agent_id);
  if (!ship || !agent) return;
  const name = get().projects.find((p) => p.id === pid)?.name ?? pid;
  const r = ship.report;
  const where = ship.current_branch ?? ship.branch ?? "the remote";
  const lines = [`Pushed **${name}** to \`${where}\`.`, ""];
  for (const l of ship.links ?? []) lines.push(`- Open ${l.label}: ${l.url}`);
  if (r?.fixed.length) {
    lines.push("", `**Verify (${r.fixed.length}):**`);
    for (const it of r.fixed) lines.push(`- [ ] ${it.title}${it.how_to_verify ? ` — ${it.how_to_verify}` : ""}`);
  }
  if (r?.not_fixed.length) {
    lines.push("", `**Not fixed (${r.not_fixed.length}):**`);
    for (const it of r.not_fixed) lines.push(`- ${it.title}${it.blocker ? ` — _blocked:_ ${it.blocker}` : ""}`);
  }
  mockAssistant(agent, lines.join("\n"));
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

/** Mock: the user answered (or dismissed) Claude's open questions. */
export function mockClearQuestions(pid: string) {
  if (!get().ships[pid]?.questions?.length) return;
  patchShip(pid, (s) => {
    s.questions = [];
  });
}

/** Mock POST /ship/ack. */
export function mockShipAck(pid: string) {
  patchShip(pid, (s) => {
    s.ready_notice = false;
  });
}

export { emit as emitMockEvent };
