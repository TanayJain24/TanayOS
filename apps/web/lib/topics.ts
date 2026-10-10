// Topic folders: every conversation belongs to a project, "general", or a user-created custom topic.

import type { Conversation, Project, Topic } from "./types";

export const GENERAL = "general";
export const GENERAL_COLOR = "#8b8fa3";
export const CUSTOM_COLOR = "#a78bfa";

export interface TopicInfo {
  id: string;
  title: string;
  kind: Topic["kind"];
  color: string;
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
  if (t) return { id: t.id, title: t.title, kind: "custom", color: t.color ?? CUSTOM_COLOR };
  return { id: GENERAL, title: "General", kind: "general", color: GENERAL_COLOR };
}

/** Every topic a chat can live in: projects, general, then custom topics. */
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
