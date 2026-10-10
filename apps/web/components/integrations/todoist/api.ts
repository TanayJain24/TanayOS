// Todoist integration client: /api/integrations/todoist/* (services/orchestrator/.../integrations/todoist.py).
// With ?mock=1 everything is served from an in-memory fake so the card is usable offline.
import { API_URL, mockEnabled } from "@/lib/config";

export type SyncMode = "all" | "remind" | "off";

export interface TodoistCheck {
  at: string;
  ok: boolean;
  detail: string;
  changed?: number;
  full?: boolean;
}

export interface TodoistSettings {
  sync_mode: SyncMode;
  complete_two_way: boolean;
  auto_from_report: boolean;
  notify_report_offers: boolean;
  auto_map_projects: boolean;
  label: string;
}

export interface TodoistMapping {
  project_id: string;
  project_name: string;
  todoist_project_id: string | null;
  todoist_project_name: string | null;
}

export interface TodoistStatus {
  connected: boolean;
  token_hint: string | null;
  token_check: TodoistCheck | null;
  last_sync: TodoistCheck | null;
  poll_seconds: number;
  settings: TodoistSettings;
  mappings: TodoistMapping[];
  counts: { total: number; open: number; linked: number };
}

export interface TodoistProject {
  id: string;
  name: string;
  parent_id: string | null;
  path: string;
  inbox: boolean;
}

export interface ReportOfferItem {
  key: string;
  title: string;
  blocker: string;
  detail: string;
  added: boolean;
  url: string | null;
}

export interface ReportOffer {
  project_id: string;
  project_name: string;
  agent_id: string | null;
  items: ReportOfferItem[];
  pending: number;
}

const BASE = "/api/integrations/todoist";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  if (mockEnabled()) return mockCall<T>(path, init);
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 20_000);
  try {
    const res = await fetch(`${API_URL}${BASE}${path}`, {
      ...init,
      signal: ctrl.signal,
      headers: init?.body ? { "content-type": "application/json" } : undefined,
    });
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const b = await res.json();
        if (b?.detail) detail = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail);
      } catch {
        /* ignore */
      }
      throw new Error(detail);
    }
    return (await res.json()) as T;
  } finally {
    clearTimeout(timer);
  }
}

const body = (b: unknown): RequestInit => ({ body: JSON.stringify(b) });

export const todoistApi = {
  status: () => call<TodoistStatus>("/status"),
  setToken: (token: string) => call<TodoistStatus>("/token", { method: "PUT", ...body({ token }) }),
  deleteToken: () => call<TodoistStatus>("/token", { method: "DELETE" }),
  test: () => call<{ ok: boolean; detail: string; due_today?: number }>("/test", { method: "POST" }),
  sync: () => call<TodoistCheck>("/sync", { method: "POST" }),
  projects: (refresh = false) => call<TodoistProject[]>(`/projects${refresh ? "?refresh=true" : ""}`),
  saveSettings: (patch: Partial<TodoistSettings>) => call<TodoistStatus>("/settings", { method: "PUT", ...body(patch) }),
  setMapping: (project_id: string, todoist_project_id: string | null) =>
    call<TodoistStatus>("/mapping", { method: "PUT", ...body({ project_id, todoist_project_id }) }),
  autoMap: (project_id: string) => call<TodoistStatus>(`/mapping/${encodeURIComponent(project_id)}/auto`, { method: "POST" }),
  reportOffers: () => call<ReportOffer[]>("/report-offers"),
  fromReport: (project_id: string, keys?: string[]) =>
    call<{ created: unknown[]; existing: number; report: ReportOffer }>(`/from-report/${encodeURIComponent(project_id)}`, {
      method: "POST",
      ...body({ keys: keys ?? null }),
    }),
};

// ------------------------------------------------------------------ mock (?mock=1)
interface MockState {
  status: TodoistStatus;
  projects: TodoistProject[];
  offers: ReportOffer[];
}

let mock: MockState | null = null;

function mockState(): MockState {
  if (mock) return mock;
  const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
  mock = {
    status: {
      connected: true,
      token_hint: "…9f3a",
      token_check: { at: ago(42), ok: true, detail: "token valid (7 projects)" },
      last_sync: { at: ago(1), ok: true, detail: "3 item(s) checked, 1 change(s)", changed: 1 },
      poll_seconds: 120,
      settings: {
        sync_mode: "remind",
        complete_two_way: true,
        auto_from_report: false,
        notify_report_offers: true,
        auto_map_projects: true,
        label: "tanayos",
      },
      mappings: [
        { project_id: "pantheon", project_name: "Pantheon", todoist_project_id: "p2", todoist_project_name: "TanayOS / Pantheon" },
        { project_id: "tanayos", project_name: "TanayOS", todoist_project_id: null, todoist_project_name: null },
        { project_id: "school", project_name: "School", todoist_project_id: "p5", todoist_project_name: "Purdue" },
      ],
      counts: { total: 14, open: 6, linked: 4 },
    },
    projects: [
      { id: "p0", name: "Inbox", parent_id: null, path: "Inbox", inbox: true },
      { id: "p1", name: "TanayOS", parent_id: null, path: "TanayOS", inbox: false },
      { id: "p2", name: "Pantheon", parent_id: "p1", path: "TanayOS / Pantheon", inbox: false },
      { id: "p5", name: "Purdue", parent_id: null, path: "Purdue", inbox: false },
      { id: "p6", name: "Personal", parent_id: null, path: "Personal", inbox: false },
    ],
    offers: [
      {
        project_id: "pantheon",
        project_name: "Pantheon",
        agent_id: "agent_mock",
        pending: 2,
        items: [
          { key: "k1", title: "Stripe webhook signature check", blocker: "Needs STRIPE_WEBHOOK_SECRET in .env.local", detail: "", added: false, url: null },
          { key: "k2", title: "Lesson PDF export", blocker: "Upload endpoint needs a size limit", detail: "", added: false, url: null },
        ],
      },
    ],
  };
  return mock;
}

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

async function mockCall<T>(path: string, init?: RequestInit): Promise<T> {
  await sleep(250);
  const m = mockState();
  const method = init?.method ?? "GET";
  const b = init?.body ? JSON.parse(String(init.body)) : {};
  const s = m.status;
  const clone = <X,>(x: X) => JSON.parse(JSON.stringify(x)) as X;
  if (path === "/status") return clone(s) as T;
  if (path === "/token" && method === "PUT") {
    if (!/^[A-Za-z0-9_-]{20,80}$/.test(String(b.token ?? "").trim()))
      throw new Error("That doesn't look like a Todoist API token (40 hex characters).");
    s.connected = true;
    s.token_hint = `…${String(b.token).trim().slice(-4)}`;
    s.token_check = { at: new Date().toISOString(), ok: true, detail: "token valid (5 projects)" };
    return clone(s) as T;
  }
  if (path === "/token" && method === "DELETE") {
    Object.assign(s, { connected: false, token_hint: null, token_check: null, last_sync: null });
    return clone(s) as T;
  }
  if (!s.connected && path !== "/report-offers") throw new Error("Todoist isn't connected: paste an API token.");
  if (path === "/test") return { ok: true, detail: "token valid (5 projects)", due_today: 3 } as T;
  if (path === "/sync") {
    s.last_sync = { at: new Date().toISOString(), ok: true, detail: "2 item(s) checked, 0 change(s)", changed: 0 };
    return clone(s.last_sync) as T;
  }
  if (path.startsWith("/projects")) return clone(m.projects) as T;
  if (path === "/settings") {
    s.settings = { ...s.settings, ...b };
    return clone(s) as T;
  }
  if (path === "/mapping") {
    const row = s.mappings.find((r) => r.project_id === b.project_id);
    if (row) {
      row.todoist_project_id = b.todoist_project_id;
      row.todoist_project_name = m.projects.find((p) => p.id === b.todoist_project_id)?.path ?? null;
    }
    return clone(s) as T;
  }
  const auto = path.match(/^\/mapping\/([^/]+)\/auto$/);
  if (auto) {
    const row = s.mappings.find((r) => r.project_id === decodeURIComponent(auto[1]));
    if (row) {
      const id = `p${m.projects.length + 10}`;
      m.projects.push({ id, name: row.project_name, parent_id: "p1", path: `TanayOS / ${row.project_name}`, inbox: false });
      row.todoist_project_id = id;
      row.todoist_project_name = `TanayOS / ${row.project_name}`;
    }
    return clone(s) as T;
  }
  if (path === "/report-offers") return clone(m.offers.filter((o) => o.pending > 0)) as T;
  const fr = path.match(/^\/from-report\/([^/]+)$/);
  if (fr) {
    const offer = m.offers.find((o) => o.project_id === decodeURIComponent(fr[1]));
    if (!offer) throw new Error("unknown project");
    const keys: string[] | null = b.keys ?? null;
    let n = 0;
    for (const it of offer.items) {
      if (!it.added && (!keys || keys.includes(it.key))) {
        it.added = true;
        it.url = `https://todoist.com/app/task/mock${it.key}`;
        n++;
      }
    }
    offer.pending = offer.items.filter((i) => !i.added).length;
    s.counts.total += n;
    s.counts.open += n;
    return { created: Array.from({ length: n }), existing: 0, report: clone(offer) } as T;
  }
  throw new Error(`mock: unhandled ${method} ${path}`);
}
