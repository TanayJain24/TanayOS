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
  mockHistoryPage,
  mockEcho,
  mockRunChecks,
  mockClearQuestions,
  mockShipAck,
  mockShipPromote,
  mockShipPush,
  mockMoveMessages,
  mockStashConversation,
  refreshConversations,
  registerMockAgent,
  rememberConversation,
} from "./live";
import { MOCK_DIFF, mockId, mockPlacement, mockReply } from "./mock";
import { GENERAL, canonicalChatId, topicActivity, topicChatId, topicInfo, topicOfChat, topicSlug } from "./topics";
import { isAgentActive, useStore } from "./store";
import { attentionKey } from "./attention";
import { verdictOf } from "./progress";
import { openSite } from "./launch";
import { API_URL } from "./config";
import type {
  Agent,
  AttentionKind,
  ChatAttachment,
  ChatMessage,
  Conversation,
  Project,
  ProjectAttention,
  ProjectStatus,
  ReviewVerdict,
  SendBackResult,
  ShipState,
  Topic,
} from "./types";

const get = () => useStore.getState();
/** True unless mock mode was explicitly enabled: offline / connecting still hit the real API (and fail). */
const isLive = () => get().mode !== "mock";

/* ------------------------------ topic chats ------------------------------ */
// One chat per topic: every project, General and each custom topic has a single long-running conversation.

const byTime = (a: ChatMessage, b: ChatMessage) => (a.created_at < b.created_at ? -1 : 1);

/** Messages per history page (newest page on open, older pages on scroll-up). */
export const CHAT_PAGE = 50;

const chatState = () => {
  const s = get();
  return { conversations: s.conversations, topicChats: s.topicChats, projects: s.projects, topics: s.topics };
};

const topicTitle = (id: string) => topicInfo(id, get().projects, get().topics).title;

/** Make sure the sidebar / header know which topic a chat belongs to (a row the server hasn't listed yet). */
function ensureConversationRow(id: string, topic: string) {
  if (get().conversations.some((c) => c.id === id)) return;
  const now = new Date().toISOString();
  get().set({
    conversations: [...get().conversations, { id, title: topicTitle(topic), created_at: now, updated_at: now, message_count: 0, topic }],
  });
}

/** "New topic" from anywhere (⌘⇧O, the palette): open the sidebar's name field. */
export function startNewTopic() {
  const wide = typeof window !== "undefined" && window.matchMedia("(min-width: 768px)").matches;
  get().set({ creatingTopic: true, ...(wide ? { sidebarCollapsed: false } : { sidebarOpen: true }) });
}

/** Open a topic's single chat (the newest page of it). */
export async function openTopic(topic: string): Promise<void> {
  let id = topicChatId(topic, chatState());
  if (!id && !isLive()) id = canonicalChatId(topic);
  if (!id && isLive() && Object.keys(get().topicChats).length) {
    // a server that knows about canonical chats returns (or creates) the topic's one chat
    try {
      const c = await api.createConversation({ topic });
      id = c.id;
      get().set({ topicChats: { ...get().topicChats, [topic]: c.id } });
    } catch {
      /* fall through to a draft */
    }
  }
  if (!id) {
    // older server and the topic has no chat yet: it's created with the first message
    const prev = get().activeConversation;
    if (!isLive() && prev) mockStashConversation(prev, get().chat);
    get().set({ activeConversation: null, chat: [], chatHasMore: false, chatLoadingOlder: false, chatPending: false, sidebarOpen: false, draftTopic: topic });
    rememberConversation(null);
    return;
  }
  ensureConversationRow(id, topic);
  get().set({ draftTopic: null });
  await openConversation(id);
}

export async function openConversation(id: string, opts: { force?: boolean } = {}): Promise<void> {
  const s = get();
  if (!opts.force && s.activeConversation === id && s.chat.length) {
    get().set({ sidebarOpen: false });
    return;
  }
  if (!isLive() && s.activeConversation && s.activeConversation !== id) mockStashConversation(s.activeConversation, s.chat);
  const unread = { ...s.unread };
  delete unread[id];
  const keep = opts.force && s.activeConversation === id ? s.chat : [];
  const page = isLive() ? null : mockHistoryPage(id, null, CHAT_PAGE);
  get().set({
    activeConversation: id,
    chat: page ? page.messages : keep,
    chatHasMore: page ? page.has_more : false,
    chatLoadingOlder: false,
    unread,
    chatPending: false,
    sidebarOpen: false,
    draftTopic: null,
  });
  rememberConversation(id);
  if (!isLive()) return;
  try {
    const res = await api.chatPage(id, { limit: CHAT_PAGE });
    if (get().activeConversation !== id) return; // switched again meanwhile
    get().set({ chat: res.messages, chatHasMore: res.has_more });
  } catch {
    /* keep what we have */
  }
}

/** Infinite scroll: prepend the page before the oldest loaded message. Returns how many were added. */
export async function loadOlderMessages(): Promise<number> {
  const s = get();
  const id = s.activeConversation;
  if (!id || !s.chatHasMore || s.chatLoadingOlder) return 0;
  const first = s.chat.find((m) => !m.id.startsWith("local_"));
  if (!first) {
    get().set({ chatHasMore: false });
    return 0;
  }
  get().set({ chatLoadingOlder: true });
  try {
    let page;
    if (isLive()) page = await api.chatPage(id, { limit: CHAT_PAGE, before: first.id });
    else {
      await new Promise((r) => setTimeout(r, 280)); // feel like a fetch
      page = mockHistoryPage(id, first.id, CHAT_PAGE);
    }
    if (get().activeConversation !== id) return 0;
    const have = new Set(get().chat.map((m) => m.id));
    // an older server ignores `before` and answers the newest page again: nothing new → stop asking
    const older = page.messages.filter((m) => !have.has(m.id) && m.created_at <= first.created_at);
    get().set({ chat: [...older, ...get().chat], chatHasMore: page.has_more && older.length > 0 });
    return older.length;
  } catch {
    return 0;
  } finally {
    if (get().activeConversation === id) get().set({ chatLoadingOlder: false });
  }
}

/** Topic of the open chat. Follow-ups default to its project. */
export function currentTopicId(): string {
  const s = get();
  if (!s.activeConversation) return s.draftTopic ?? GENERAL;
  return topicOfChat(s.activeConversation, chatState());
}

/** "+ New topic": a user-created custom topic with its own single chat (TanayOS never creates topics on its own). */
export async function createTopic(title: string): Promise<Topic | null> {
  const t = title.trim();
  if (!t) return null;
  const existing = get().topics.find((x) => x.title.toLowerCase() === t.toLowerCase());
  if (existing) {
    await openTopic(existing.id);
    return existing;
  }
  const topic: Topic = isLive()
    ? await api.createTopic(t)
    : { id: topicSlug(t), title: t, kind: "custom", created_at: new Date().toISOString(), conversation_id: canonicalChatId(topicSlug(t)) };
  get().set({
    topics: [...get().topics.filter((x) => x.id !== topic.id), { ...topic, kind: "custom" }],
    ...(topic.conversation_id ? { topicChats: { ...get().topicChats, [topic.id]: topic.conversation_id } } : {}),
  });
  await openTopic(topic.id);
  return topic;
}

export async function renameTopic(id: string, title: string): Promise<void> {
  const t = title.trim();
  if (!t) return;
  const before = get().topics;
  get().set({ topics: before.map((x) => (x.id === id ? { ...x, title: t } : x)) });
  if (!isLive()) return;
  try {
    await api.renameTopic(id, t);
  } catch (err) {
    get().set({ topics: before });
    throw err;
  }
}

/** Delete a custom topic and its chat (messages included). Only from the user's confirm click. */
export async function deleteTopic(id: string): Promise<void> {
  const s = get();
  const { ids } = topicActivity(id, chatState());
  const before = { topics: s.topics, conversations: s.conversations, draftTopic: s.draftTopic, topicChats: s.topicChats };
  const topicChats = { ...s.topicChats };
  delete topicChats[id];
  const wasOpen = (s.activeConversation && ids.includes(s.activeConversation)) || (!s.activeConversation && s.draftTopic === id);
  get().set({
    topics: s.topics.filter((x) => x.id !== id),
    conversations: s.conversations.filter((c) => !ids.includes(c.id)),
    draftTopic: s.draftTopic === id ? null : s.draftTopic,
    topicChats,
  });
  if (wasOpen) void openTopic(GENERAL);
  if (!isLive()) {
    ids.forEach(mockDropConversation);
    return;
  }
  try {
    await api.deleteTopic(id);
    void refreshConversations();
  } catch (err) {
    get().set(before);
    throw err;
  }
}

/** "Clear chat": delete every message of a topic's chat; the (empty) chat stays. Only from the user's confirm click. */
export async function clearTopicChat(topic: string): Promise<void> {
  const s = get();
  const canonical = s.topicChats[topic];
  const { ids } = topicActivity(topic, chatState());
  const before = { conversations: s.conversations, chat: s.chat, chatHasMore: s.chatHasMore };
  const open = !!s.activeConversation && ids.includes(s.activeConversation);
  const chips = Object.fromEntries(Object.entries(s.moveChips).filter(([, c]) => !ids.includes(c.to)));
  get().set({
    conversations: s.conversations.map((c) => (ids.includes(c.id) ? { ...c, message_count: 0 } : c)),
    moveChips: chips,
    ...(open ? { chat: [], chatHasMore: false } : {}),
  });
  if (!isLive()) {
    ids.forEach((id) => mockStashConversation(id, [], true));
    return;
  }
  try {
    if (canonical) await api.clearConversation(canonical);
    else {
      // older server without /clear (and without canonical chats): its topic chats are plain conversations
      for (const id of ids) await api.deleteConversation(id);
      if (open) get().set({ activeConversation: null, draftTopic: topic });
    }
    void refreshConversations();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 404 || err.status === 405) && canonical) {
      get().set(before);
      throw new Error("This server can't clear chats yet — update the TanayOS backend.");
    }
    get().set(before);
    throw err;
  }
}

/** The active conversation id, creating the topic's chat first when it doesn't exist yet (older server). */
async function ensureConversation(): Promise<string> {
  const active = get().activeConversation;
  if (active) return active;
  const now = new Date().toISOString();
  const topic = get().draftTopic ?? GENERAL;
  let id = canonicalChatId(topic);
  if (isLive()) {
    try {
      id = (await api.createConversation({ topic, title: topicTitle(topic) })).id;
    } catch {
      id = "default"; // older server without /conversations
    }
  }
  const conv: Conversation = { id, title: topicTitle(topic), created_at: now, updated_at: now, message_count: 0, topic };
  get().set({
    activeConversation: id,
    draftTopic: null,
    conversations: [conv, ...get().conversations.filter((c) => c.id !== id)],
    // older servers have no canonical chats (topicChats stays empty and the newest conversation of a topic is used)
    ...(!isLive() || Object.keys(get().topicChats).length ? { topicChats: { ...get().topicChats, [topic]: id } } : {}),
  });
  rememberConversation(id);
  return id;
}

/** Bump (or add) a conversation row for a filed exchange so its topic shows it right away. */
function bumpConversation(id: string, topic: string, at: string, added: number, title?: string) {
  const list = get().conversations;
  const cur = list.find((c) => c.id === id);
  const next: Conversation = cur
    ? { ...cur, updated_at: at > cur.updated_at ? at : cur.updated_at, message_count: cur.message_count + added, topic: cur.topic ?? topic }
    : { id, title: title ?? topicTitle(topic), created_at: at, updated_at: at, message_count: added, topic };
  get().set({ conversations: [next, ...list.filter((c) => c.id !== id)].sort((x, y) => (x.updated_at < y.updated_at ? 1 : -1)) });
}

/** Id of the user message the reply answers (the closest user message before it). */
function exchangeUserId(list: ChatMessage[], replyId: string): string | null {
  const i = list.findIndex((m) => m.id === replyId);
  for (let j = i - 1; j >= 0; j--) if (list[j].role === "user") return list[j].id;
  return null;
}

/**
 * The reply landed in another conversation than the one the user sent from (the server filed the exchange into
 * another topic's chat): follow it there — the user's message moves with it (no duplicate left behind) — and show
 * "Moved to X · Undo · Keep here".
 */
function followMovedReply(reply: ChatMessage, sentFrom: string, localId: string, userId: string | null) {
  const s = get();
  const dest = reply.conversation_id;
  const topic = reply.moved?.topic ?? topicOfChat(dest, chatState());
  get().set({ moveChips: { ...s.moveChips, [reply.id]: { from: sentFrom, to: dest, topic, userId } } });
  if (isLive()) {
    bumpConversation(dest, topic, reply.created_at, 2, topicTitle(topic));
    if (Object.keys(s.topicChats).length && !s.topicChats[topic]) get().set({ topicChats: { ...get().topicChats, [topic]: dest } });
  }
  const name = topicTitle(topic);

  if (s.activeConversation === sentFrom) {
    const echo = s.chat.find((m) => m.id === localId);
    const rest = s.chat.filter((m) => m.id !== localId);
    if (!isLive()) mockStashConversation(sentFrom, rest);
    const unread = { ...s.unread };
    delete unread[dest];
    // carry the user's message over so the exchange appears there at once; the newest page replaces it with the real copy
    const page = isLive() ? null : mockHistoryPage(dest, null, CHAT_PAGE);
    const carried = page ? page.messages : [...(echo ? [{ ...echo, conversation_id: dest }] : []), reply];
    get().set({ activeConversation: dest, chat: carried, chatHasMore: page ? page.has_more : false, chatLoadingOlder: false, unread });
    rememberConversation(dest);
    if (isLive()) {
      void api
        .chatPage(dest, { limit: CHAT_PAGE })
        .then((res) => {
          if (get().activeConversation !== dest || !res.messages.some((m) => m.id === reply.id)) return;
          get().set({ chat: res.messages, chatHasMore: res.has_more });
        })
        .catch(() => {});
    }
  } else {
    // the user already went elsewhere: leave them there, the destination just gets an unread dot
    get().set({ chat: get().chat.filter((m) => m.id !== localId) });
    if (!isLive()) mockStashConversation(sentFrom, mockConversationMessages(sentFrom).filter((m) => m.id !== localId), true);
    get().addChat(reply);
  }
  toast(`Moved to ${name}`, {
    description: `Filed into the ${name} chat.`,
    action: { label: "Undo", onClick: () => void undoMove(reply.id) },
  });
}

/** Messages of a conversation (the open one from the store, others from the server / mock store). */
async function messagesOf(conversationId: string): Promise<ChatMessage[]> {
  if (get().activeConversation === conversationId && !get().chat.some((m) => m.id.startsWith("local_"))) return get().chat;
  if (!isLive()) return get().activeConversation === conversationId ? get().chat : mockConversationMessages(conversationId);
  return [...(await api.chatHistory(conversationId, CHAT_PAGE))].sort(byTime);
}

async function moveMessages(ids: string[], to: string): Promise<void> {
  if (isLive()) await api.moveMessages(ids, to);
  else mockMoveMessages(ids, to);
}

/** Undo an auto-move: the exchange goes back to the chat it was sent from, and so does the user. */
export async function undoMove(replyId: string): Promise<void> {
  const chip = get().moveChips[replyId];
  if (!chip) return;
  try {
    let userId = chip.userId && !chip.userId.startsWith("local_") ? chip.userId : null;
    if (!userId) userId = exchangeUserId(await messagesOf(chip.to), replyId);
    await moveMessages([userId, replyId].filter((x): x is string => !!x), chip.from);
    const chips = { ...get().moveChips };
    delete chips[replyId];
    get().set({ moveChips: chips });
    if (isLive()) bumpConversation(chip.from, topicOfChat(chip.from, chatState()), new Date().toISOString(), 2);
    await openConversation(chip.from, { force: true });
    void refreshConversations();
    toast.success("Moved back", { description: "Kept in the chat you sent it from." });
  } catch (err) {
    toast.error("Couldn't undo the move", { description: err instanceof Error ? err.message : String(err) });
  }
}

/** "Keep here": the move was right; just drop the chip. */
export function keepMove(replyId: string) {
  const chips = { ...get().moveChips };
  delete chips[replyId];
  get().set({ moveChips: chips });
}

/** "Looks like Racing AI — Move there": file this exchange into that topic's chat (the user's click only). */
export async function acceptSuggestedMove(replyId: string): Promise<void> {
  const s = get();
  const from = s.activeConversation;
  const reply = s.chat.find((m) => m.id === replyId);
  const sug = reply?.suggest_move;
  if (!from || !reply || !sug) return;
  try {
    // destination = the topic's single chat (created on demand)
    let dest = sug.conversation_id ?? topicChatId(sug.topic, chatState());
    if (!dest) {
      dest = isLive() ? (await api.createConversation({ topic: sug.topic, title: topicTitle(sug.topic) })).id : canonicalChatId(sug.topic);
      ensureConversationRow(dest, sug.topic);
      if (!isLive() || Object.keys(get().topicChats).length) get().set({ topicChats: { ...get().topicChats, [sug.topic]: dest } });
    }
    const userId = exchangeUserId(await messagesOf(from), replyId);
    await moveMessages([userId, replyId].filter((x): x is string => !!x), dest);
    get().set({ moveChips: { ...get().moveChips, [replyId]: { from, to: dest, topic: sug.topic, userId } } });
    if (isLive()) bumpConversation(dest, sug.topic, new Date().toISOString(), 2);
    await openConversation(dest, { force: true });
    void refreshConversations();
  } catch (err) {
    toast.error("Couldn't move it", { description: err instanceof Error ? err.message : String(err) });
  }
}

/** Mock: route + file like the server does (sticky project, auto-move on a clear mention, suggestion otherwise). */
async function mockSend(message: string, conversationId: string, localId: string, hasImage: boolean): Promise<ChatMessage> {
  const s = get();
  const topic = topicOfChat(conversationId, chatState());
  const isProject = s.projects.some((p) => p.id === topic);
  mockAnswerQuestions(message);
  await new Promise((r) => setTimeout(r, 450 + Math.random() * 500));
  const placement = hasImage ? null : mockPlacement(message, topic, get().projects);
  const sticky = placement?.kind === "move" ? placement.project.id : isProject ? topic : null;
  const { reply, agent } = mockReply(message, get().projects, hasImage, Date.now(), sticky);
  let msg: ChatMessage = { ...reply, conversation_id: conversationId };

  if (placement?.kind === "move") {
    const target = placement.project;
    const now = new Date().toISOString();
    // the target topic's single chat
    const dest = topicChatId(target.id, chatState()) ?? canonicalChatId(target.id);
    ensureConversationRow(dest, target.id);
    if (!get().topicChats[target.id]) get().set({ topicChats: { ...get().topicChats, [target.id]: dest } });
    const echo = get().chat.find((m) => m.id === localId);
    const userMsg: ChatMessage = {
      ...(echo ?? { content: message, route: null, provider: null, agent_id: null, handoff_url: null, role: "user" as const, created_at: now }),
      id: mockId("msg"),
      conversation_id: dest,
    };
    msg = {
      ...msg,
      conversation_id: dest,
      moved: { from_conversation_id: conversationId, to_conversation_id: dest, topic: target.id, reason: `mentions ${target.name}`, confidence: 0.92 },
    };
    mockStashConversation(dest, [...mockConversationMessages(dest), userMsg, msg]);
    bumpConversation(dest, target.id, now, 2, target.name);
    followMovedReply(msg, conversationId, localId, userMsg.id);
  } else {
    if (placement?.kind === "suggest") msg = { ...msg, suggest_move: { topic: placement.project.id, conversation_id: null, label: placement.project.name } };
    get().addChat(msg);
  }
  if (agent) registerMockAgent(agent);
  return msg;
}

export async function sendChat(message: string, attachments: ChatAttachment[] = []): Promise<ChatMessage | null> {
  if (get().mode === "offline") {
    toast.error("TanayOS backend is offline", { description: "Message not sent. Start it with scripts/dev.sh — the UI reconnects automatically." });
    return null;
  }
  const now = Date.now();
  const localId = `local_${now}`;
  const conversationId = await ensureConversation();
  get().addChat({
    id: localId,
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
      if (reply.conversation_id && reply.conversation_id !== conversationId) followMovedReply(reply, conversationId, localId, null);
      else get().addChat(reply);
      void refreshConversations(); // picks up the server's title / counts
      return reply;
    }
    return await mockSend(message, conversationId, localId, attachments.length > 0);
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

/* ------------------------------ archive ------------------------------ */

/** PATCH /api/projects/{id} {status}. Kept here (not in api.ts) so it stays self-contained. */
async function patchProjectStatus(id: string, status: ProjectStatus): Promise<Project> {
  const res = await fetch(`${API_URL}/api/projects/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* ignore */
    }
    throw new ApiError(detail || `HTTP ${res.status}`, res.status);
  }
  return (await res.json()) as Project;
}

/** Optimistic status flip; reverts (and rethrows) if the server refuses. Mock mode: local only. */
async function setProjectStatus(id: string, status: ProjectStatus): Promise<void> {
  const before = get().projects.find((p) => p.id === id);
  if (!before || before.status === status) return;
  get().upsertProject({ id, status });
  if (!isLive()) return;
  try {
    get().upsertProject(await patchProjectStatus(id, status));
  } catch (err) {
    get().upsertProject({ id, status: before.status });
    throw err;
  }
}

/** Hide a project from the rail / constellation / attention. Chats, files and history are kept. */
export const archiveProject = (id: string) => setProjectStatus(id, "ARCHIVED");
export const unarchiveProject = (id: string) => setProjectStatus(id, "ACTIVE");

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
