"use client";

import { create } from "zustand";
import type { Health } from "./api";
import { asProgress, reviewOf } from "./progress";
import type {
  Agent,
  AgentStatus,
  ChatMessage,
  ClaudeUsageSnapshot,
  Conversation,
  DevServerStatus,
  ModelInfo,
  Project,
  ReviewVerdict,
  ShipConfig,
  ShipState,
  Task,
  TaskStatus,
  TanayEvent,
  Topic,
} from "./types";

/** An exchange TanayOS (or the user) just filed into another chat: the inline "Moved to X · Undo · Keep here" chip. */
export interface MoveChip {
  /** Conversation the user sent it from (Undo moves it back there). */
  from: string;
  /** Conversation it lives in now. */
  to: string;
  topic: string;
  /** The user message of the exchange, when known (otherwise the message right before the reply). */
  userId?: string | null;
}

/**
 * connecting: first probe in flight · live: talking to the orchestrator · offline: orchestrator unreachable
 * (last real data stays on screen, marked stale; reconnecting with backoff) · mock: demo data, explicit opt-in only.
 */
export type ConnectionMode = "connecting" | "live" | "offline" | "mock";

export interface OutputBuffer {
  /** chunks ordered by seq */
  items: { seq: number; chunk: string }[];
  /** true once the initial backlog (GET /output) has been merged */
  loaded: boolean;
}

export const ACTIVE_AGENT: AgentStatus[] = ["QUEUED", "STARTING", "RUNNING", "WAITING"];
export const isAgentActive = (a: Pick<Agent, "status">) => ACTIVE_AGENT.includes(a.status);

const MAX_EVENTS = 300;
const MAX_OUTPUT_ITEMS = 5000;

interface State {
  mode: ConnectionMode;
  wsConnected: boolean;
  /** offline: when the next reconnect attempt fires (ms epoch). */
  retryAt: number | null;
  /** offline: when the backend was last seen (ms epoch), null if never this session. */
  lastLiveAt: number | null;
  health: Health | null;
  projects: Project[];
  agents: Agent[];
  tasks: Task[];
  events: TanayEvent[]; // newest first
  usage: ClaudeUsageSnapshot | null;
  models: ModelInfo[];
  /** Messages of the active conversation only, oldest first (the loaded pages: newest page first, older ones on scroll). */
  chat: ChatMessage[];
  chatPending: boolean;
  /** Older messages exist before `chat[0]` (load them with `before`). */
  chatHasMore: boolean;
  /** An older page is loading. */
  chatLoadingOlder: boolean;
  /** topic id → its single chat's conversation id (GET /topics `conversation_id`; empty on older servers). */
  topicChats: Record<string, string>;
  /** The sidebar's "New topic" name field is open (⌘⇧O / the palette open it from anywhere). */
  creatingTopic: boolean;
  /** Conversation list, newest (updated_at) first. */
  conversations: Conversation[];
  /** The open topic chat; null = a topic whose chat doesn't exist yet (older server; created on the first message). */
  activeConversation: string | null;
  /** Conversations that got a message while not open. */
  unread: Record<string, boolean>;
  /** Custom topics (GET /topics; projects + general are implicit). */
  topics: Topic[];
  /** Topic of the open chat while its conversation doesn't exist yet (older server). */
  draftTopic: string | null;
  /** Assistant reply id → move chip, for exchanges moved this session. */
  moveChips: Record<string, MoveChip>;
  /** Sidebar groups the user opened (true) / closed (false), e.g. "Archived"; unset = default. Remembered per browser. */
  folderOpen: Record<string, boolean>;
  /** Desktop: sidebar collapsed to icons. */
  sidebarCollapsed: boolean;
  /** Narrow screens: sidebar slide-over open. */
  sidebarOpen: boolean;
  /** Desktop: right project rail collapsed to small circles. */
  railCollapsed: boolean;
  /** Narrow screens: project rail slide-over open. */
  railOpen: boolean;
  /** Attention items the user dismissed locally (attentionKey → true); the server forgets them on its own. */
  attentionDismissed: Record<string, true>;
  /** Text to put in the chat composer (e.g. "@pantheon " from the rail's Answer); nonce re-triggers the same text. */
  composerDraft: { text: string; nonce: number } | null;
  outputs: Record<string, OutputBuffer>;
  /** ShipState keyed by project_id */
  ships: Record<string, ShipState>;
  /** projects/*.yaml `ship:` config keyed by project_id (when the server sends it) */
  shipConfigs: Record<string, ShipConfig>;
  devServers: Record<string, DevServerStatus>;

  set: (partial: Partial<State>) => void;
  upsertProject: (p: Partial<Project> & { id: string }) => void;
  upsertAgent: (a: Partial<Agent> & { id: string }) => void;
  upsertTask: (t: Partial<Task> & { id: string }) => void;
  pushEvent: (e: TanayEvent) => void;
  addChat: (m: ChatMessage) => void;
  setOutputBacklog: (agentId: string, chunks: string[], startSeq?: number) => void;
  appendOutput: (agentId: string, chunk: string, seq?: number) => void;
  upsertShip: (state: ShipState) => void;
  setShipConfig: (projectId: string, config: ShipConfig) => void;
  setDevServer: (projectId: string, status: DevServerStatus) => void;
  /** Optimistically tick a ship report item (does not bump updated_at, so the server's answer still wins). */
  setReportChecked: (projectId: string, section: "fixed" | "not_fixed", index: number, checked: boolean) => void;
  /** Optimistically set a report item's verdict (+ note); recomputes ShipState.review. Does not bump updated_at. */
  setReportVerdict: (projectId: string, section: "fixed" | "not_fixed", index: number, verdict: ReviewVerdict, note?: string) => void;
}

function upsert<T extends { id: string }>(list: T[], item: Partial<T> & { id: string }, prepend = false): T[] {
  const idx = list.findIndex((x) => x.id === item.id);
  if (idx === -1) return prepend ? [item as T, ...list] : [...list, item as T];
  const next = list.slice();
  next[idx] = { ...list[idx], ...item };
  return next;
}

/** Bump a conversation for a new message (re-sorting newest first); unknown ids get a placeholder row. */
function touchConversation(list: Conversation[], m: ChatMessage): Conversation[] {
  if (!m.conversation_id || m.id.startsWith("local_")) return list;
  const cur = list.find((c) => c.id === m.conversation_id);
  const firstUser = m.role === "user" && (!cur || !cur.message_count || cur.title === "New chat");
  const next: Conversation = cur
    ? {
        ...cur,
        updated_at: m.created_at > cur.updated_at ? m.created_at : cur.updated_at,
        message_count: cur.message_count + 1,
        title: firstUser ? chatTitle(m.content) : cur.title,
        topic: cur.topic ?? m.moved?.topic,
      }
    : {
        id: m.conversation_id,
        title: m.role === "user" ? chatTitle(m.content) : "New chat",
        created_at: m.created_at,
        updated_at: m.created_at,
        message_count: 1,
        ...(m.moved?.topic ? { topic: m.moved.topic } : {}),
      };
  return [next, ...list.filter((c) => c.id !== next.id)].sort((x, y) => (x.updated_at < y.updated_at ? 1 : -1));
}

/** Title from the first user message (the server does the same). */
export function chatTitle(text: string): string {
  const t = text.replace(/\s+/g, " ").trim();
  if (!t) return "New chat";
  return t.length > 48 ? `${t.slice(0, 47).trimEnd()}…` : t;
}

export const useStore = create<State>((set) => ({
  mode: "connecting",
  wsConnected: false,
  retryAt: null,
  lastLiveAt: null,
  health: null,
  projects: [],
  agents: [],
  tasks: [],
  events: [],
  usage: null,
  models: [],
  chat: [],
  chatPending: false,
  chatHasMore: false,
  chatLoadingOlder: false,
  topicChats: {},
  creatingTopic: false,
  conversations: [],
  activeConversation: null,
  unread: {},
  topics: [],
  draftTopic: null,
  moveChips: {},
  folderOpen: {},
  sidebarCollapsed: false,
  sidebarOpen: false,
  railCollapsed: false,
  railOpen: false,
  attentionDismissed: {},
  composerDraft: null,
  outputs: {},
  ships: {},
  shipConfigs: {},
  devServers: {},

  set: (partial) => set(partial),

  upsertShip: (state) =>
    set((s) => {
      const prev = s.ships[state.project_id];
      // ignore out-of-order updates
      if (prev && prev.updated_at && state.updated_at && state.updated_at < prev.updated_at) return s;
      return { ships: { ...s.ships, [state.project_id]: state } };
    }),
  setShipConfig: (projectId, config) => set((s) => ({ shipConfigs: { ...s.shipConfigs, [projectId]: config } })),
  setDevServer: (projectId, status) => set((s) => ({ devServers: { ...s.devServers, [projectId]: status } })),
  setReportChecked: (projectId, section, index, checked) =>
    set((s) => {
      const ship = s.ships[projectId];
      const items = ship?.report?.[section];
      if (!ship?.report || !items?.[index]) return s;
      const next = items.map((it, i) => (i === index ? { ...it, checked } : it));
      return { ships: { ...s.ships, [projectId]: { ...ship, report: { ...ship.report, [section]: next } } } };
    }),

  setReportVerdict: (projectId, section, index, verdict, note) =>
    set((s) => {
      const ship = s.ships[projectId];
      const items = ship?.report?.[section];
      if (!ship?.report || !items?.[index]) return s;
      const next = items.map((it, i) =>
        i === index ? { ...it, verdict, checked: verdict === "fixed", ...(note !== undefined ? { note } : {}) } : it,
      );
      const report = { ...ship.report, [section]: next };
      // marking another item needs_work re-arms the "Needs work" attention (mirrors the server)
      const sent_back = verdict === "needs_work" && items[index].verdict !== "needs_work" ? false : ship.sent_back;
      return { ships: { ...s.ships, [projectId]: { ...ship, report, review: reviewOf(report), sent_back } } };
    }),

  upsertProject: (p) => set((s) => ({ projects: upsert(s.projects, p) })),
  upsertAgent: (a) => set((s) => ({ agents: upsert(s.agents, a, true) })),
  upsertTask: (t) => set((s) => ({ tasks: upsert(s.tasks, t, true) })),

  pushEvent: (e) =>
    set((s) => (s.events.some((x) => x.id === e.id) ? s : { events: [e, ...s.events].slice(0, MAX_EVENTS) })),

  addChat: (m) =>
    set((s) => {
      const conversations = touchConversation(s.conversations, m);
      // A message for a conversation that isn't open: remember it as unread, don't show it here.
      if (m.conversation_id && m.conversation_id !== s.activeConversation) {
        return { conversations, unread: { ...s.unread, [m.conversation_id]: true } };
      }
      if (s.chat.some((x) => x.id === m.id)) return { chat: s.chat.map((x) => (x.id === m.id ? m : x)) };
      if (m.role === "user") {
        // Replace the optimistic local copy of this message, if any.
        const local = s.chat.findIndex((x) => x.id.startsWith("local_") && x.content === m.content);
        if (local !== -1) {
          const chat = s.chat.slice();
          chat[local] = m;
          return { chat, conversations };
        }
      }
      return { chat: [...s.chat, m], conversations };
    }),
  setOutputBacklog: (agentId, chunks, startSeq = 0) =>
    set((s) => {
      const backlog = chunks.map((chunk, i) => ({ seq: startSeq + i, chunk }));
      const lastSeq = backlog.length ? backlog[backlog.length - 1].seq : startSeq - 1;
      const live = (s.outputs[agentId]?.items ?? []).filter((x) => x.seq > lastSeq);
      return { outputs: { ...s.outputs, [agentId]: { items: [...backlog, ...live].slice(-MAX_OUTPUT_ITEMS), loaded: true } } };
    }),

  appendOutput: (agentId, chunk, seq) =>
    set((s) => {
      const buf = s.outputs[agentId] ?? { items: [], loaded: false };
      const last = buf.items.length ? buf.items[buf.items.length - 1].seq : -1;
      const nextSeq = typeof seq === "number" ? seq : last + 1;
      if (nextSeq <= last) return s; // duplicate / already in backlog
      const items = [...buf.items, { seq: nextSeq, chunk }].slice(-MAX_OUTPUT_ITEMS);
      return { outputs: { ...s.outputs, [agentId]: { ...buf, items } } };
    }),
}));

const AGENT_EVENT_STATUS: Partial<Record<string, AgentStatus>> = {
  "agent.started": "RUNNING",
  "agent.completed": "COMPLETED",
  "agent.failed": "FAILED",
};
const TASK_EVENT_STATUS: Partial<Record<string, TaskStatus>> = {
  "task.started": "IN_PROGRESS",
  "task.completed": "DONE",
  "task.failed": "FAILED",
};

const looksLike = (d: unknown, keys: string[]): d is Record<string, unknown> =>
  !!d && typeof d === "object" && keys.every((k) => k in (d as object));

/**
 * Apply a server event to the store. Returns which collections might be stale
 * (the payload shapes for some events are loose, so the caller can refetch).
 */
export function applyEvent(e: TanayEvent): { stale: ("projects" | "agents" | "tasks")[] } {
  const s = useStore.getState();
  const d = (e.data ?? {}) as Record<string, unknown>;
  const stale: ("projects" | "agents" | "tasks")[] = [];

  if (e.type === "agent.output") {
    if (e.agent_id && typeof d.chunk === "string") s.appendOutput(e.agent_id, d.chunk, typeof d.seq === "number" ? d.seq : undefined);
    return { stale };
  }

  if (e.type === "agent.progress") {
    // High-frequency: patch the agent, keep it out of the activity feed.
    const progress = asProgress(d);
    if (e.agent_id && progress) {
      if (s.agents.some((a) => a.id === e.agent_id)) s.upsertAgent({ id: e.agent_id, progress });
      else stale.push("agents");
    }
    return { stale };
  }

  if (e.type === "ship.updated") {
    const raw: unknown = looksLike(d.ship, ["project_id", "stage"]) ? d.ship : d;
    const ship = (looksLike(raw, ["project_id", "stage"]) ? raw : null) as ShipState | null;
    if (ship) {
      const prev = s.ships[ship.project_id];
      s.upsertShip({ ...ship, steps: ship.steps ?? [], queue: ship.queue ?? [] });
      // Step output streams as ship.updated too; only log stage changes in the activity feed.
      if (!prev || prev.stage !== ship.stage) s.pushEvent({ ...e, project_id: e.project_id ?? ship.project_id, data: { stage: ship.stage } });
    }
    return { stale };
  }

  // Live attention pushes are derived state, not activity.
  if (!(e.type === "project.updated" && d.reason === "attention")) s.pushEvent(e);

  switch (e.type) {
    case "agent.status":
    case "agent.started":
    case "agent.completed":
    case "agent.failed": {
      const agentObj = (looksLike(d.agent, ["id", "status"]) ? d.agent : looksLike(d, ["id", "status", "task"]) ? d : null) as Agent | null;
      if (agentObj) s.upsertAgent(agentObj);
      else if (e.agent_id) {
        const status = (d.status as AgentStatus) ?? AGENT_EVENT_STATUS[e.type];
        const known = s.agents.some((a) => a.id === e.agent_id);
        if (known && status) {
          s.upsertAgent({
            id: e.agent_id,
            status,
            ...(typeof d.exit_code === "number" ? { exit_code: d.exit_code } : {}),
            ...(status === "COMPLETED" || status === "FAILED" || status === "STOPPED" ? { finished_at: e.ts } : {}),
          });
        }
        if (!known) stale.push("agents");
      }
      if (e.type !== "agent.status") stale.push("projects");
      break;
    }
    case "task.created":
    case "task.started":
    case "task.updated":
    case "task.completed":
    case "task.failed": {
      const taskObj = (looksLike(d.task, ["id", "title"]) ? d.task : looksLike(d, ["id", "title", "status"]) ? d : null) as Task | null;
      if (taskObj) s.upsertTask(taskObj);
      else if (e.task_id && s.tasks.some((t) => t.id === e.task_id)) {
        const status = (d.status as TaskStatus) ?? TASK_EVENT_STATUS[e.type];
        if (status) s.upsertTask({ id: e.task_id, status });
      } else stale.push("tasks");
      stale.push("projects");
      break;
    }
    case "project.created":
    case "project.updated": {
      const p = (looksLike(d.project, ["id"]) ? d.project : looksLike(d, ["id", "name"]) ? d : null) as Project | null;
      if (p) s.upsertProject(p);
      else if (e.project_id && s.projects.some((x) => x.id === e.project_id)) s.upsertProject({ id: e.project_id, ...(d as Partial<Project>) });
      else stale.push("projects");
      break;
    }
    case "chat.message":
      if (looksLike(d, ["id", "role", "content"])) s.addChat(d as unknown as ChatMessage);
      break;
    case "usage.claude":
      if (looksLike(d, ["windows"])) s.set({ usage: d as unknown as ClaudeUsageSnapshot });
      else {
        const snap = (e.data as Record<string, unknown>)?.snapshot;
        if (looksLike(snap, ["windows"])) s.set({ usage: snap as unknown as ClaudeUsageSnapshot });
      }
      break;
  }
  return { stale };
}

/* ---------- selectors ---------- */

export const selectRunningAgents = (s: State) => s.agents.filter(isAgentActive).length;

export function projectAgentCount(agents: Agent[], projectId: string) {
  return agents.filter((a) => a.project_id === projectId && isAgentActive(a)).length;
}

export function projectHasFailure(agents: Agent[], projectId: string) {
  // most recent agent for project failed
  const mine = agents.filter((a) => a.project_id === projectId);
  if (!mine.length) return false;
  const latest = mine.reduce((a, b) => ((a.started_at ?? "") > (b.started_at ?? "") ? a : b));
  return latest.status === "FAILED";
}
