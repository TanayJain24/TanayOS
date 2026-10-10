"use client";

// Classes state for the sidebar group + the Class settings sheet. The class topics themselves live in the main
// store (GET /topics lists them as custom topics "class-<code>"); this keeps their settings metadata and makes sure
// every class has a topic row + chat id even before /topics is re-read (and in ?mock=1).

import { useEffect } from "react";
import { create } from "zustand";
import { openTopic } from "@/lib/actions";
import { refreshConversations, refreshTopics } from "@/lib/live";
import { useStore } from "@/lib/store";
import type { Topic } from "@/lib/types";
import { GENERAL, isClassId } from "@/lib/topics";
import * as api from "./classes-api";
import type { ClassInfo } from "./classes-api";

interface ClassesState {
  classes: ClassInfo[];
  loaded: boolean;
  error: string | null;
  /** Class whose settings sheet is open (id), or null. */
  settingsFor: string | null;
  settingsTab: "directions" | "claude_md" | "context" | "folder";
  set: (patch: Partial<ClassesState>) => void;
}

export const useClassesStore = create<ClassesState>((set) => ({
  classes: [],
  loaded: false,
  error: null,
  settingsFor: null,
  settingsTab: "directions",
  set: (patch) => set(patch),
}));

/** Put every class into the main store's topics + topicChats (and drop deleted ones). */
function syncTopics(classes: ClassInfo[]) {
  const s = useStore.getState();
  const ids = new Set(classes.map((c) => c.id));
  const kept = s.topics.filter((t) => !isClassId(t.id) || ids.has(t.id));
  const byId = new Map(kept.map((t) => [t.id, t]));
  const next: Topic[] = [...kept];
  for (const c of classes) {
    const have = byId.get(c.id);
    if (have) {
      if (have.title !== c.title) next[next.indexOf(have)] = { ...have, title: c.title };
    } else next.push({ id: c.id, title: c.title, kind: "custom", created_at: c.created_at ?? undefined, conversation_id: c.conversation_id });
  }
  const topicChats = { ...s.topicChats };
  for (const id of Object.keys(topicChats)) if (isClassId(id) && !ids.has(id)) delete topicChats[id];
  for (const c of classes) topicChats[c.id] ??= c.conversation_id;
  const changed = next.length !== s.topics.length || next.some((t, i) => t !== s.topics[i]) || Object.keys(topicChats).length !== Object.keys(s.topicChats).length;
  if (changed) s.set({ topics: next, topicChats });
}

let inflight: Promise<void> | null = null;

export function loadClasses(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const classes = await api.listClasses();
      useClassesStore.getState().set({ classes, loaded: true, error: null });
      syncTopics(classes);
    } catch (err) {
      useClassesStore.getState().set({ loaded: true, error: err instanceof Error ? err.message : String(err) });
    } finally {
      inflight = null;
    }
  })();
  return inflight;
}

/** Load once the connection mode is known; reload when it changes (mock ↔ live). */
export function useLoadClasses() {
  const mode = useStore((s) => s.mode);
  useEffect(() => {
    if (mode === "connecting") return;
    void loadClasses();
  }, [mode]);
}

function upsert(c: ClassInfo) {
  const st = useClassesStore.getState();
  const rest = st.classes.filter((x) => x.id !== c.id);
  const row: ClassInfo = { ...c };
  delete row.settings;
  delete row.queued_runs;
  delete row.active_agent_id;
  const classes = [...rest, row].sort((a, b) => a.title.localeCompare(b.title));
  st.set({ classes });
  syncTopics(classes);
}

export async function addClass(body: Parameters<typeof api.createClass>[0]): Promise<ClassInfo> {
  const c = await api.createClass(body);
  upsert(c);
  void refreshTopics();
  void refreshConversations();
  return c;
}

export async function patchClass(id: string, patch: api.ClassPatch): Promise<ClassInfo> {
  const c = await api.updateClass(id, patch);
  upsert(c);
  if (patch.name !== undefined) {
    void refreshTopics();
    void refreshConversations();
  }
  return c;
}

export async function removeClass(id: string): Promise<void> {
  await api.deleteClass(id);
  const st = useClassesStore.getState();
  const classes = st.classes.filter((x) => x.id !== id);
  st.set({ classes, settingsFor: st.settingsFor === id ? null : st.settingsFor });
  syncTopics(classes);
  const main = useStore.getState();
  if (main.activeConversation === `chat-${id}` || main.draftTopic === id) void openTopic(GENERAL);
  void refreshTopics();
  void refreshConversations();
}

export function openClassSettings(id: string, tab: ClassesState["settingsTab"] = "directions") {
  useClassesStore.getState().set({ settingsFor: id, settingsTab: tab });
}

/** "373" for CS 373 — the monogram on the class's sidebar icon. */
export function monogramOf(id: string, classes: ClassInfo[]): string {
  const c = classes.find((x) => x.id === id);
  const code = c?.code ?? id.replace(/^class-/, "");
  const m = code.match(/(\d+)$/);
  return m ? m[1].slice(0, 3) : code.slice(0, 3).toUpperCase();
}
