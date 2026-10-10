// Classes API (/api/integrations/classes) + an in-memory mock for ?mock=1. See docs/CONTRACTS.md "Classes".

import { API_URL } from "@/lib/config";
import { useStore } from "@/lib/store";

export type ClassFileKey = "directions" | "claude_md" | "context";

export interface ClassSettings {
  directions: string;
  claude_md: string;
  context: string;
}

export interface ClassInfo {
  /** "class-cs373" */
  id: string;
  /** "cs373" */
  code: string;
  /** "CS 373" */
  display_code: string;
  /** "CS 373 · Data Mining" */
  title: string;
  name: string;
  aliases: string[];
  folder: string | null;
  folder_exists: boolean;
  folder_has_claude_md: boolean;
  /** The class's single chat ("chat-class-cs373"). */
  conversation_id: string;
  parent: string;
  kind: "class";
  created_at?: string | null;
  /** Only on GET/PATCH/POST of one class. */
  settings?: ClassSettings;
  queued_runs?: number;
  active_agent_id?: string | null;
}

export interface DetectedFolder {
  code: string;
  display_code: string;
  folder: string;
  name: string;
  alt_codes: string[];
  exists: boolean;
}

export interface ClassPatch {
  name?: string;
  folder?: string;
  aliases?: string[];
  directions?: string;
  claude_md?: string;
  context?: string;
}

const BASE = "/api/integrations/classes";
const isMock = () => useStore.getState().mode === "mock";

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${BASE}${path}`, {
    ...init,
    headers: init.body ? { "Content-Type": "application/json" } : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

/* ------------------------------ mock ------------------------------ */

const DEFAULT_DIRECTIONS =
  "<!-- How should TanayOS help with this class? These are added to every answer in this class's chat. -->\n" +
  "- Explain step by step and show the reasoning, using this class's notation and methods.\n";
const MOCK_ROOT = "/Users/you/PurdueSem5";

const mockSettings: Record<string, ClassSettings> = {};
let mockClasses: ClassInfo[] | null = null;

function mockMake(code: string, name: string, folder: string | null, aliases: string[] = []): ClassInfo {
  const m = code.match(/^([a-z]+)(\d+)$/);
  const display = m ? `${m[1].toUpperCase()} ${m[2]}` : code.toUpperCase();
  mockSettings[code] ??= { directions: DEFAULT_DIRECTIONS, claude_md: "", context: "" };
  return {
    id: `class-${code}`,
    code,
    display_code: display,
    title: name ? `${display} · ${name}` : display,
    name,
    aliases,
    folder,
    folder_exists: !!folder,
    folder_has_claude_md: code === "cs471",
    conversation_id: `chat-class-${code}`,
    parent: "classes",
    kind: "class",
  };
}

function mockList(): ClassInfo[] {
  if (!mockClasses) {
    mockClasses = [
      mockMake("cs373", "Data Mining & Machine Learning", `${MOCK_ROOT}/CS373`),
      mockMake("cs471", "Introduction to Artificial Intelligence", `${MOCK_ROOT}/CS471`, ["cs439", "cs 439"]),
    ];
    mockSettings.cs373.directions =
      "- Explain step by step.\n- For graded homework, don't give final answers: give hints and check my work.\n";
    mockSettings.cs373.context = "Professor: TBD. Grading: homework 40%, midterm 25%, final 35%.\n";
  }
  return mockClasses;
}

const withSettings = (c: ClassInfo): ClassInfo => ({ ...c, settings: { ...mockSettings[c.code] }, queued_runs: 0, active_agent_id: null });

function normalizeCode(raw: string): string | null {
  const m = raw.trim().replace(/^class-/i, "").match(/^([A-Za-z]{2,5})[\s\-_]*(\d{3})(\d{2})?$/);
  return m ? `${m[1].toLowerCase()}${m[2]}` : null;
}

function mockFind(ref: string): ClassInfo {
  const code = normalizeCode(ref);
  const c = mockList().find((x) => x.code === code);
  if (!c) throw new Error(`class ${ref} not found`);
  return c;
}

/* ------------------------------ API ------------------------------ */

export async function listClasses(): Promise<ClassInfo[]> {
  if (isMock()) return mockList().map((c) => ({ ...c }));
  const body = await call<{ classes: ClassInfo[] }>("");
  return body.classes;
}

export async function getClass(id: string): Promise<ClassInfo> {
  if (isMock()) return withSettings(mockFind(id));
  return call<ClassInfo>(`/${encodeURIComponent(id)}`);
}

export async function detectFolders(): Promise<DetectedFolder[]> {
  if (isMock()) {
    const have = new Set(mockList().map((c) => c.code));
    return [{ code: "ma265", display_code: "MA 265", folder: `${MOCK_ROOT}/MA265`, name: "Linear Algebra", alt_codes: [], exists: have.has("ma265") }];
  }
  return (await call<{ folders: DetectedFolder[] }>("/detect")).folders;
}

export async function createClass(body: { code: string; name?: string; folder?: string; aliases?: string[] }): Promise<ClassInfo> {
  if (isMock()) {
    const code = normalizeCode(body.code);
    if (!code) throw new Error(`${body.code} doesn't look like a course code (e.g. CS 373)`);
    if (mockList().some((c) => c.code === code)) throw new Error(`${code.toUpperCase()} already exists`);
    const c = mockMake(code, body.name?.trim() ?? "", body.folder?.trim() || null, body.aliases ?? []);
    mockClasses = [...mockList(), c].sort((a, b) => a.title.localeCompare(b.title));
    return withSettings(c);
  }
  return call<ClassInfo>("", { method: "POST", body: JSON.stringify(body) });
}

export async function updateClass(id: string, patch: ClassPatch): Promise<ClassInfo> {
  if (isMock()) {
    const c = mockFind(id);
    const s = mockSettings[c.code];
    for (const k of ["directions", "claude_md", "context"] as const) if (patch[k] !== undefined) s[k] = patch[k]!;
    const next: ClassInfo = { ...c };
    if (patch.name !== undefined) {
      next.name = patch.name.trim();
      next.title = next.name ? `${c.display_code} · ${next.name}` : c.display_code;
    }
    if (patch.aliases !== undefined) next.aliases = patch.aliases;
    if (patch.folder !== undefined) {
      next.folder = patch.folder.trim() || null;
      next.folder_exists = !!next.folder;
    }
    mockClasses = mockList().map((x) => (x.id === c.id ? next : x));
    return withSettings(next);
  }
  return call<ClassInfo>(`/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(patch) });
}

export async function saveClassFile(id: string, key: ClassFileKey, content: string): Promise<string> {
  if (isMock()) {
    mockSettings[mockFind(id).code][key] = content;
    return content;
  }
  const r = await call<{ content: string }>(`/${encodeURIComponent(id)}/files/${key}`, { method: "PUT", body: JSON.stringify({ content }) });
  return r.content;
}

export async function deleteClass(id: string): Promise<void> {
  if (isMock()) {
    const c = mockFind(id);
    mockClasses = mockList().filter((x) => x.id !== c.id);
    return;
  }
  await call(`/${encodeURIComponent(id)}`, { method: "DELETE" });
}
