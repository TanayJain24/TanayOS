"use client";

// User actions. Each one talks to the orchestrator. Mock behaviour is used only when mock (demo) mode was
// explicitly enabled (?mock=1 / NEXT_PUBLIC_TANAYOS_MOCK=1) — when the backend is offline actions fail
// honestly instead of faking a response.

import { toast } from "sonner";
import { api, ApiError, type ProjectDetail, type QueuedStart } from "./api";
import {
  emitMockEvent,
  mockConversationMessages,
  mockDropConversation,
  mockEcho,
  mockRunChecks,
  mockClearQuestions,
  mockShipAck,
  mockShipPromote,
  mockShipPush,
  mockStashConversation,
  refreshConversations,
  registerMockAgent,
  rememberConversation,
} from "./live";
import { MOCK_DIFF, mockId, mockReply } from "./mock";
import { chatTitle, isAgentActive, useStore } from "./store";
import { attentionKey } from "./attention";
import { verdictOf } from "./progress";
import { openSite } from "./launch";
import type { Agent, AttentionKind, ChatAttachment, ChatMessage, ProjectAttention, ReviewVerdict, SendBackResult, ShipState } from "./types";

const get = () => useStore.getState();
/** True unless mock mode was explicitly enabled: offline / connecting still hit the real API (and fail). */
const isLive = () => get().mode !== "mock";

/* ------------------------------ conversations ------------------------------ */

/** Start a fresh chat. The conversation itself is created on the first message. */
export function newChat() {
  const prev = get().activeConversation;
  if (!isLive() && prev) mockStashConversation(prev, get().chat);
  get().set({ activeConversation: null, chat: [], chatPending: false, sidebarOpen: false });
  rememberConversation(null);
}

export async function openConversation(id: string): Promise<void> {
  const s = get();
  if (s.activeConversation === id && s.chat.length) {
    get().set({ sidebarOpen: false });
    return;
  }
  if (!isLive() && s.activeConversation) mockStashConversation(s.activeConversation, s.chat);
  const unread = { ...s.unread };
  delete unread[id];
  get().set({ activeConversation: id, chat: isLive() ? [] : mockConversationMessages(id), unread, chatPending: false, sidebarOpen: false });
  rememberConversation(id);
  if (!isLive()) return;
  try {
    const history = await api.chatHistory(id);
    if (get().activeConversation !== id) return; // switched again meanwhile
    get().set({ chat: [...history].sort((a, b) => (a.created_at < b.created_at ? -1 : 1)) });
  } catch {
    /* keep empty */
  }
}

export async function renameConversation(id: string, title: string): Promise<void> {
  const t = title.trim();
  if (!t) return;
  const before = get().conversations;
  get().set({ conversations: before.map((c) => (c.id === id ? { ...c, title: t } : c)) });
  if (!isLive()) return;
  try {
    await api.renameConversation(id, t);
  } catch (err) {
    get().set({ conversations: before });
    throw err;
  }
}

/** Only ever called from the user's confirm click in the history list. */
export async function deleteConversation(id: string): Promise<void> {
  const before = get().conversations;
  get().set({ conversations: before.filter((c) => c.id !== id) });
  if (get().activeConversation === id) newChat();
  if (!isLive()) {
    mockDropConversation(id);
    return;
  }
  try {
    await api.deleteConversation(id);
  } catch (err) {
    get().set({ conversations: before });
    throw err;
  }
}

/** The active conversation id, creating one first when this is a fresh "New chat". */
async function ensureConversation(firstMessage: string): Promise<string> {
  const active = get().activeConversation;
  if (active) return active;
  const now = new Date().toISOString();
  let id = mockId("conv");
  let title = chatTitle(firstMessage);
  if (isLive()) {
    try {
      const c = await api.createConversation();
      id = c.id;
      title = c.title && c.title !== "New chat" ? c.title : title;
    } catch {
      id = "default"; // older server without /conversations
    }
  }
  const conv = { id, title, created_at: now, updated_at: now, message_count: 0 };
  get().set({ activeConversation: id, conversations: [conv, ...get().conversations.filter((c) => c.id !== id)] });
  rememberConversation(id);
  return id;
}

export async function sendChat(message: string, attachments: ChatAttachment[] = []): Promise<ChatMessage | null> {
  if (get().mode === "offline") {
    toast.error("TanayOS backend is offline", { description: "Message not sent. Start it with scripts/dev.sh — the UI reconnects automatically." });
    return null;
  }
  const now = Date.now();
  const conversationId = await ensureConversation(message || "[image]");
  get().addChat({
    id: `local_${now}`,
    conversation_id: conversationId,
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
      const reply = await api.chat({ message, attachments, conversation_id: conversationId });
      get().addChat(reply);
      void refreshConversations(); // picks up the server's title / counts
      return reply;
    }
    mockAnswerQuestions(message);
    await new Promise((r) => setTimeout(r, 450 + Math.random() * 500));
    const { reply, agent } = mockReply(message, get().projects, attachments.length > 0, Date.now());
    const mockMsg = { ...reply, conversation_id: conversationId };
    if (agent) registerMockAgent(agent);
    get().addChat(mockMsg);
    return mockMsg;
  } catch (err) {
    const msg: ChatMessage = {
      id: mockId("err"),
      conversation_id: conversationId,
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

/** Verdict on a report item (✓ fixed / ✗ needs work / unchecked) + note: optimistic, reverted if the server refuses. */
export async function setReportVerdict(
  id: string,
  section: "fixed" | "not_fixed",
  index: number,
  verdict: ReviewVerdict,
  note?: string,
): Promise<void> {
  const before = get().ships[id]?.report?.[section]?.[index];
  if (!before) return;
  get().setReportVerdict(id, section, index, verdict, note);
  if (!isLive()) return;
  try {
    let state: ShipState;
    try {
      state = await api.shipReportVerdict(id, { section, index, verdict, ...(note !== undefined ? { note } : {}) });
    } catch (err) {
      // older server without /report/verdict: fixed/unchecked still map onto the checkbox endpoint
      if (!(err instanceof ApiError && (err.status === 404 || err.status === 405)) || verdict === "needs_work") throw err;
      state = await api.shipReportCheck(id, { section, index, checked: verdict === "fixed" });
    }
    if (state && typeof state === "object" && "stage" in state) get().upsertShip(state);
  } catch (err) {
    get().setReportVerdict(id, section, index, verdictOf(before), before.note ?? "");
    throw err;
  }
}

/** Mock: the prompt the server would build for a send-back run. */
function sendBackPrompt(ship: ShipState, note?: string): { prompt: string; items: number } {
  const items = (ship.report?.fixed ?? []).filter((it) => verdictOf(it) === "needs_work");
  const lines = [`Follow-up from verification — ${items.length} item${items.length === 1 ? "" : "s"} still need work:`];
  for (const it of items) lines.push(`- ${it.title}${it.note ? ` — user: ${it.note}` : ""}`);
  if (note) lines.push("", note);
  return { prompt: lines.join("\n"), items: items.length };
}

/** "Send N back to Claude": a follow-up run for every needs_work item (started, or queued behind a running agent). */
export async function sendBackToClaude(id: string, note?: string): Promise<SendBackResult> {
  if (isLive()) {
    const res = await api.shipSendBack(id, note);
    void loadShip(id); // ship.updated normally covers this; refresh in case the socket is down
    return res;
  }
  const ship = get().ships[id];
  if (!ship) throw new Error("No ship state for this project");
  const { prompt, items } = sendBackPrompt(ship, note);
  if (!items) throw new Error("Nothing is marked “needs work”");
  emitMockEvent({ type: "ship.updated", project_id: id, agent_id: ship.agent_id, data: { ...ship, sent_back: true, updated_at: new Date().toISOString() } as unknown as Record<string, unknown> });
  const res = await startAgent(id, prompt);
  if ("queued" in res && res.queued) return { status: "queued", position: res.position, items };
  return { status: "started", agent_id: (res as Agent).id, items };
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
  return devServerAction(id, running ? "start" : "stop");
}

/** Start / Stop / Restart from the project page or Settings. Start + Restart also warm the site up server-side. */
export async function devServerAction(id: string, action: "start" | "stop" | "restart"): Promise<void> {
  if (isLive()) {
    const res =
      action === "start" ? await api.devServerStart(id) : action === "stop" ? await api.devServerStop(id) : await api.devServerRestart(id);
    // start/stop responses may omit `managed` on older servers; only a TanayOS-started server is managed
    get().setDevServer(id, { ...res, managed: res.managed ?? action !== "stop" });
    return;
  }
  const running = action !== "stop";
  await new Promise((r) => setTimeout(r, running ? 900 : 300));
  const now = Date.now() / 1000;
  get().setDevServer(
    id,
    running
      ? { running: true, url: "http://localhost:3000", pid: 51234, managed: true, state: "running", started_at: now, uptime_s: 0 }
      : { running: false, url: "http://localhost:3000", pid: null, managed: false, state: "stopped" },
  );
}

/* ------------------------------ "Task done" ------------------------------ */

/**
 * Open a project's site in a new tab via /launch (starts the dev server if it's down, waits until it serves).
 * Call this synchronously from a click handler only — TanayOS never opens windows on its own (and popup
 * blockers would stop it anyway).
 */
export function openUrl(url: string | null | undefined, projectId?: string | null): void {
  openSite(url, projectId);
}

/** Clear a project's "Task done" notice (optimistic; the server's answer wins). */
export async function ackShip(id: string): Promise<void> {
  const cur = get().ships[id];
  if (!cur?.ready_notice) return;
  // keep updated_at so the server's (newer) state is never rejected as out-of-order
  get().upsertShip({ ...cur, ready_notice: false });
  if (!isLive()) {
    mockShipAck(id);
    return;
  }
  try {
    const state = await api.shipAck(id);
    if (state && typeof state === "object" && "stage" in state) get().upsertShip(state);
  } catch {
    /* older server without /ship/ack: the local dismissal is enough */
  }
}

/* ------------------------------ attention (project rail) ------------------------------ */

/** Mock: a message that names a project with open questions answers them (the server does this by routing). */
function mockAnswerQuestions(message: string) {
  const text = message.toLowerCase();
  for (const p of get().projects) {
    if (!get().ships[p.id]?.questions?.length) continue;
    const words = [p.id, p.name, ...p.aliases].map((w) => w.toLowerCase());
    const esc = (w: string) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    if (words.some((w) => new RegExp(`(^|[^a-z0-9])${esc(w)}($|[^a-z0-9])`).test(text))) mockClearQuestions(p.id);
  }
}

/** Dismiss one kind (or all) of a project's attention: optimistic, then POST .../attention/clear. */
export async function dismissAttention(projectId: string, items: ProjectAttention[], kind?: AttentionKind): Promise<void> {
  const targets = items.filter((a) => !kind || a.kind === kind);
  if (!targets.length) return;
  const dismissed = { ...get().attentionDismissed };
  for (const a of targets) dismissed[attentionKey(projectId, a)] = true;
  get().set({ attentionDismissed: dismissed });
  if (!isLive()) {
    if (targets.some((a) => a.kind === "task_done")) void ackShip(projectId);
    if (targets.some((a) => a.kind === "needs_answer")) mockClearQuestions(projectId);
    return;
  }
  try {
    const project = await api.clearAttention(projectId, kind);
    if (project && typeof project === "object" && "id" in project) get().upsertProject(project);
  } catch {
    // older server without /attention/clear: the local dismissal stays; still ack a "Task done" notice
    if (targets.some((a) => a.kind === "task_done")) void ackShip(projectId);
  }
}

async function openConversationOf(item?: ProjectAttention | null) {
  const conv = item?.conversation_id;
  if (conv && conv !== get().activeConversation && (get().conversations.some((c) => c.id === conv) || !isLive())) {
    await openConversation(conv);
  }
}

/** "Answer": open the conversation that holds the question and pre-fill the composer with "@<project> ". */
export async function answerProject(projectId: string, item?: ProjectAttention | null): Promise<void> {
  await openConversationOf(item);
  get().set({ composerDraft: { text: `@${projectId} `, nonce: Date.now() }, railOpen: false });
}

/** "Start": run the pending suggested command (same as clicking its button in the chat). */
export async function confirmSuggested(item: ProjectAttention): Promise<void> {
  if (!item.command) return;
  await openConversationOf(item);
  get().set({ railOpen: false });
  await sendChat(item.command);
}
