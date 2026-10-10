// Memory REST client (/api/integrations/memory) with an in-browser mock for ?mock=1 demo mode.

import { API_URL, mockEnabled } from "@/lib/config";

export type MemoryKind = "preference" | "fact" | "workflow" | "person";
export type MemoryOrigin = "explicit" | "auto" | "manual";

export interface MemoryItem {
  id: string;
  scope: string; // "global" | "project:<id>" | "topic:<id>"
  kind: MemoryKind;
  text: string;
  source: string;
  origin: MemoryOrigin;
  created_at: string;
  last_used_at: string | null;
  pinned: boolean;
  reviewed: boolean;
  confidence: number;
}

export interface MemoryScope {
  scope: string;
  label: string;
  kind: "global" | "project" | "topic";
}

export interface MemorySettings {
  auto_capture: boolean;
}

export interface MemoryList {
  items: MemoryItem[];
  count: number;
  settings: MemorySettings;
  scopes: MemoryScope[];
}

export const KINDS: { id: MemoryKind; label: string; color: string }[] = [
  { id: "preference", label: "Preference", color: "#7c9cff" },
  { id: "fact", label: "Fact", color: "#a1a1aa" },
  { id: "workflow", label: "Workflow", color: "#34d399" },
  { id: "person", label: "Person", color: "#f472b6" },
];

export const MAX_TEXT = 200;

const BASE = `${API_URL}/api/integrations/memory`;

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: init?.body ? { "content-type": "application/json" } : undefined,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const j = (await res.json()) as { detail?: unknown };
      if (typeof j.detail === "string") detail = j.detail;
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

// ---------------------------------------------------------------- mock (demo mode only)

const ago = (h: number) => new Date(Date.now() - h * 3_600_000).toISOString();
let mockItems: MemoryItem[] = [
  { id: "mem_m1", scope: "global", kind: "preference", text: "Keep answers short — bullets over paragraphs", source: "chat:chat-general", origin: "explicit", created_at: ago(240), last_used_at: ago(2), pinned: true, reviewed: true, confidence: 1 },
  { id: "mem_m2", scope: "global", kind: "fact", text: "I'm a junior at Purdue studying CS", source: "manual", origin: "manual", created_at: ago(500), last_used_at: ago(30), pinned: false, reviewed: true, confidence: 1 },
  { id: "mem_m3", scope: "global", kind: "person", text: "My advisor is Prof. Lee (CS 373)", source: "chat:chat-general", origin: "explicit", created_at: ago(90), last_used_at: null, pinned: false, reviewed: true, confidence: 1 },
  { id: "mem_m4", scope: "project:tanayos", kind: "preference", text: "Always run the tests before pushing", source: "chat:chat-tanayos", origin: "explicit", created_at: ago(50), last_used_at: ago(1), pinned: true, reviewed: true, confidence: 1 },
  { id: "mem_m5", scope: "project:tanayos", kind: "workflow", text: "I prefer pnpm over npm for the web app", source: "auto:msg-1", origin: "auto", created_at: ago(3), last_used_at: null, pinned: false, reviewed: false, confidence: 0.82 },
  { id: "mem_m6", scope: "project:pantheon", kind: "fact", text: "Pantheon staging deploys to Vercel previews", source: "manual", origin: "manual", created_at: ago(700), last_used_at: ago(80), pinned: false, reviewed: true, confidence: 1 },
];
let mockSettings: MemorySettings = { auto_capture: true };
const mockScopes: MemoryScope[] = [
  { scope: "global", label: "You", kind: "global" },
  { scope: "project:tanayos", label: "TanayOS", kind: "project" },
  { scope: "project:pantheon", label: "Pantheon", kind: "project" },
  { scope: "topic:classes", label: "Classes", kind: "topic" },
];

function mockList(q?: string): MemoryList {
  const ql = (q ?? "").trim().toLowerCase();
  const items = mockItems.filter((i) => !ql || i.text.toLowerCase().includes(ql) || i.scope.includes(ql));
  return { items, count: items.length, settings: mockSettings, scopes: mockScopes };
}

function mockCheck(text: string) {
  const t = text.trim();
  if (!t) throw new Error("memory text is empty");
  if (t.length > MAX_TEXT) throw new Error(`memory text is too long (${t.length} > ${MAX_TEXT} characters)`);
  if (/\b(password|passcode|api key|token)\s*(is|:|=)/i.test(t)) throw new Error("memory can't hold passwords, keys, account numbers or email addresses");
}

// ---------------------------------------------------------------- API

export const memoryApi = {
  isMock: () => mockEnabled(),

  async list(q?: string): Promise<MemoryList> {
    if (mockEnabled()) return mockList(q);
    const p = new URLSearchParams();
    if (q?.trim()) p.set("q", q.trim());
    return call<MemoryList>(p.size ? `?${p}` : "");
  },

  async create(body: { text: string; scope: string; kind: MemoryKind; pinned?: boolean }): Promise<MemoryItem> {
    if (mockEnabled()) {
      mockCheck(body.text);
      const item: MemoryItem = {
        id: `mem_${Math.random().toString(16).slice(2, 12)}`, scope: body.scope, kind: body.kind, text: body.text.trim(),
        source: "manual", origin: "manual", created_at: new Date().toISOString(), last_used_at: null,
        pinned: !!body.pinned, reviewed: true, confidence: 1,
      };
      mockItems = [item, ...mockItems];
      return item;
    }
    return call<MemoryItem>("", { method: "POST", body: JSON.stringify(body) });
  },

  async update(id: string, patch: Partial<Pick<MemoryItem, "text" | "scope" | "kind" | "pinned" | "reviewed">>): Promise<MemoryItem> {
    if (mockEnabled()) {
      if (patch.text !== undefined) mockCheck(patch.text);
      let out: MemoryItem | undefined;
      mockItems = mockItems.map((i) => (i.id === id ? (out = { ...i, ...patch, reviewed: true }) : i));
      if (!out) throw new Error("memory not found");
      return out;
    }
    return call<MemoryItem>(`/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(patch) });
  },

  async pin(id: string, pinned: boolean): Promise<MemoryItem> {
    if (mockEnabled()) return memoryApi.update(id, { pinned });
    return call<MemoryItem>(`/${encodeURIComponent(id)}/pin`, { method: "PUT", body: JSON.stringify({ pinned }) });
  },

  async remove(id: string): Promise<void> {
    if (mockEnabled()) {
      mockItems = mockItems.filter((i) => i.id !== id);
      return;
    }
    await call(`/${encodeURIComponent(id)}`, { method: "DELETE" });
  },

  async clearScope(scope: string): Promise<number> {
    if (mockEnabled()) {
      const n = mockItems.filter((i) => i.scope === scope).length;
      mockItems = mockItems.filter((i) => i.scope !== scope);
      return n;
    }
    const r = await call<{ deleted: number }>(`?scope=${encodeURIComponent(scope)}`, { method: "DELETE" });
    return r.deleted;
  },

  async setSettings(patch: Partial<MemorySettings>): Promise<MemorySettings> {
    if (mockEnabled()) return (mockSettings = { ...mockSettings, ...patch });
    return call<MemorySettings>("/settings", { method: "PUT", body: JSON.stringify(patch) });
  },

  /** Download everything as JSON. */
  async exportJson(): Promise<void> {
    const data = mockEnabled()
      ? { exported_at: new Date().toISOString(), version: 1, settings: mockSettings, items: mockItems }
      : await call<unknown>("/export");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "tanayos-memory.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  },
};
