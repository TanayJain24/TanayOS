// Topic folders: every conversation belongs to a project, "general", a user-created custom topic, or a class
// (a subtopic "class-<code>" filed under the "Classes" group; the server lists classes as custom topics).

import type { Conversation, Project, Topic } from "./types";

export const GENERAL = "general";
export const GENERAL_COLOR = "#8b8fa3";
export const CUSTOM_COLOR = "#a78bfa";
export const CLASS_COLOR = "#e5e7eb";

/** The "Classes" group (a folder with no chat) and its subtopics' id prefix ("class-cs373"). */
export const CLASSES_GROUP = "classes";
export const CLASS_PREFIX = "class-";
export const isClassId = (id: string | null | undefined): id is string => !!id && id.startsWith(CLASS_PREFIX);

export interface TopicInfo {
  id: string;
  title: string;
  /** "class": a class subtopic (one chat) under the Classes group. */
  kind: Topic["kind"] | "class";
  color: string;
  /** Group topic this one is filed under (classes → "classes"). */
  parent?: string;
  /** Project topic whose project is archived (Project.status === "ARCHIVED"): filed under "Archived". */
  archived?: boolean;
}

/** Topic id of a conversation; unknown / missing → general. */
export function topicOf(c: Pick<Conversation, "topic"> | undefined | null, projects: Project[], topics: Topic[]): string {
  const t = c?.topic;
  if (!t || t === GENERAL) return GENERAL;
  if (projects.some((p) => p.id === t) || topics.some((x) => x.id === t)) return t;
  return GENERAL;
}

export function topicInfo(id: string | null | undefined, projects: Project[], topics: Topic[]): TopicInfo {
  const p = id ? projects.find((x) => x.id === id) : undefined;
  if (p) return { id: p.id, title: p.name, kind: "project", color: p.color ?? "#c9c9d6", ...(p.status === "ARCHIVED" ? { archived: true } : {}) };
  const t = id ? topics.find((x) => x.id === id && x.kind === "custom") : undefined;
  if (t && isClassId(t.id)) return { id: t.id, title: t.title, kind: "class", color: t.color ?? CLASS_COLOR, parent: CLASSES_GROUP };
  if (t) return { id: t.id, title: t.title, kind: "custom", color: t.color ?? CUSTOM_COLOR };
  return { id: GENERAL, title: "General", kind: "general", color: GENERAL_COLOR };
}

/** Every topic a chat can live in: projects, general, then custom topics and classes. */
export function allTopics(projects: Project[], topics: Topic[]): TopicInfo[] {
  return [
    ...projects.map((p) => topicInfo(p.id, projects, topics)),
    topicInfo(GENERAL, projects, topics),
    ...topics.filter((t) => t.kind === "custom").map((t) => topicInfo(t.id, projects, topics)),
  ];
}

/** Custom topic id from a title (the server does the same; used for mock / optimistic rows). */
export const topicSlug = (title: string) =>
  `topic-${
    title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 40) || "untitled"
  }`;

/* ------------------------------ one chat per topic ------------------------------ */

/** The slice of the store the topic ↔ chat lookups need. */
export interface TopicChatState {
  conversations: Conversation[];
  /** topic id → its canonical conversation id (GET /topics `conversation_id`). */
  topicChats: Record<string, string>;
  projects: Project[];
  topics: Topic[];
}

/** Canonical chat id the mock (and the new server) uses for a topic. */
export const canonicalChatId = (topicId: string) => `chat-${topicId}`;

/**
 * The topic's single chat: `conversation_id` from GET /topics, else (older server) its most recently updated
 * conversation. null = it has no chat yet.
 */
export function topicChatId(topicId: string, s: TopicChatState): string | null {
  const known = s.topicChats[topicId];
  if (known) return known;
  let best: Conversation | null = null;
  for (const c of s.conversations) {
    if (topicOf(c, s.projects, s.topics) !== topicId) continue;
    if (!best || c.updated_at > best.updated_at) best = c;
  }
  return best?.id ?? null;
}

/** Topic a conversation belongs to (canonical chats first, then the conversation's own `topic`). */
export function topicOfChat(id: string | null | undefined, s: TopicChatState): string {
  if (!id) return GENERAL;
  for (const [topic, conv] of Object.entries(s.topicChats)) {
    if (conv === id && (topic === GENERAL || s.projects.some((p) => p.id === topic) || s.topics.some((t) => t.id === topic))) return topic;
  }
  return topicOf(
    s.conversations.find((c) => c.id === id),
    s.projects,
    s.topics,
  );
}

export interface TopicActivity {
  /** Last message time (ISO), "" when the chat is empty. */
  updated: string;
  messages: number;
  /** Every conversation filed under the topic (one on new servers; older servers may still have several). */
  ids: string[];
}

export function topicActivity(topicId: string, s: TopicChatState): TopicActivity {
  const ids = new Set<string>();
  const canonical = s.topicChats[topicId];
  if (canonical) ids.add(canonical);
  let updated = "";
  let messages = 0;
  for (const c of s.conversations) {
    if (c.id !== canonical && topicOf(c, s.projects, s.topics) !== topicId) continue;
    ids.add(c.id);
    if (!c.message_count) continue;
    messages += c.message_count;
    if (c.updated_at > updated) updated = c.updated_at;
  }
  return { updated, messages, ids: [...ids] };
}

/** Sidebar order: projects by most recent activity, then General, then custom topics (archived ones last). */
export function orderTopics(all: TopicInfo[], s: TopicChatState): TopicInfo[] {
  const lastActivity = new Map(s.projects.map((p) => [p.id, p.last_activity ?? ""]));
  const recency = new Map(
    all.map((t) => {
      const chat = topicActivity(t.id, s).updated;
      const p = lastActivity.get(t.id) ?? "";
      return [t.id, chat > p ? chat : p];
    }),
  );
  const rank = (t: TopicInfo) => (t.archived ? 3 : t.kind === "project" ? 0 : t.kind === "general" ? 1 : 2);
  // classes keep a stable alphabetical order inside their group (CS 373 before CS 471)
  const byTitle = (a: TopicInfo, b: TopicInfo) => (a.kind === "class" && b.kind === "class" ? a.title.localeCompare(b.title) : 0);
  return [...all].sort(
    (a, b) => rank(a) - rank(b) || byTitle(a, b) || (recency.get(b.id) ?? "").localeCompare(recency.get(a.id) ?? ""),
  );
}
