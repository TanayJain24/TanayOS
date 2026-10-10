// Google (accounts + Calendar) REST client for /api/integrations/google, with an in-browser mock for ?mock=1.
// Calendar writes are two-step: propose() returns a preview; nothing changes until confirm(id).

import { API_URL, mockEnabled } from "@/lib/config";

export interface GoogleAccount {
  email: string;
  scopes: string[];
  services: string[]; // "calendar" | "gmail"
  connected_at: string | null;
  needs_reconnect: boolean;
  last_error?: string | null;
  last_refresh_at?: string | null;
}

export interface GoogleStatus {
  client_configured: boolean;
  client_id_hint: string | null;
  redirect_uri: string;
  accounts: GoogleAccount[];
}

export interface CalendarInfo {
  key: string; // "<email>|<calendar id>"
  id: string;
  account: string;
  summary: string;
  color: string;
  foreground: string;
  primary: boolean;
  access_role: string;
  writable: boolean;
  selected: boolean;
  hidden: boolean;
}

export interface CalEvent {
  id: string;
  key: string;
  calendar_id: string;
  calendar_key: string;
  calendar: string;
  account: string;
  color: string;
  writable: boolean;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  location: string | null;
  description: string | null;
  html_link: string | null;
  meet_link: string | null;
  busy: boolean;
  response: string | null;
  attendees: number;
  recurring: boolean;
}

export interface CalError {
  account?: string;
  calendar?: string;
  error: string;
}

export interface EventsResponse {
  events: CalEvent[];
  calendars: CalendarInfo[];
  errors: CalError[];
  start: string;
  end: string;
}

export interface Slot {
  start: string;
  end: string;
  label: string;
}

export interface CalSettings {
  work_start: number;
  work_end: number;
  default_account: string | null;
  default_calendar: string;
  hidden_calendars: string[];
}

export interface EventFields {
  title?: string;
  start?: string;
  end?: string;
  all_day?: boolean;
  location?: string;
  description?: string;
}

export interface Proposal {
  id: string;
  action: "create" | "update" | "delete";
  account: string;
  calendar_id: string;
  event_id: string | null;
  event: EventFields;
  before: CalEvent | null;
  preview: string; // markdown-ish (**bold**)
  summary: string;
  status: "pending" | "done" | "failed" | "cancelled" | "expired";
  result: { id?: string; html_link?: string | null } | null;
  error: string | null;
  created_at: string;
}

const BASE = `${API_URL}/api/integrations/google`;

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
      /* ignore */
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

const body = (b: unknown): RequestInit => ({ body: JSON.stringify(b) });

export const googleApi = {
  status: () => (mockEnabled() ? mock.status() : call<GoogleStatus>("/status")),
  setClient: (client_id: string, client_secret: string) =>
    mockEnabled() ? mock.setClient(client_id) : call<GoogleStatus>("/client", { method: "PUT", ...body({ client_id, client_secret }) }),
  clearClient: () => (mockEnabled() ? mock.clearClient() : call<GoogleStatus>("/client", { method: "DELETE" })),
  connect: (scopes: string[], loginHint?: string) => {
    if (mockEnabled()) return mock.connect();
    const q = new URLSearchParams({ scopes: scopes.join(",") });
    if (loginHint) q.set("login_hint", loginHint);
    return call<{ url: string; state: string }>(`/connect?${q}`);
  },
  disconnect: (email: string) =>
    mockEnabled() ? mock.disconnect(email) : call<{ disconnected: string; revoked: boolean }>(`/accounts/${encodeURIComponent(email)}/disconnect`, { method: "POST" }),

  calendars: () => (mockEnabled() ? mock.calendars() : call<{ calendars: CalendarInfo[]; errors: CalError[] }>("/calendar/calendars")),
  events: (start: string, end: string, refresh = false) =>
    mockEnabled()
      ? mock.events(start, end)
      : call<EventsResponse>(`/calendar/events?${new URLSearchParams({ start, end, ...(refresh ? { refresh: "1" } : {}) })}`),
  findTime: (b: { duration_minutes: number; start: string; end: string; max_slots?: number }) =>
    mockEnabled() ? mock.findTime(b) : call<{ slots: Slot[]; work_start: number; work_end: number }>("/calendar/find-time", { method: "POST", ...body(b) }),
  settings: () => (mockEnabled() ? Promise.resolve(mock.settings) : call<CalSettings>("/calendar/settings")),
  saveSettings: (patch: Partial<CalSettings>) =>
    mockEnabled() ? Promise.resolve(Object.assign(mock.settings, patch)) : call<CalSettings>("/calendar/settings", { method: "PUT", ...body(patch) }),
  propose: (b: { action: Proposal["action"]; account?: string; calendar_id?: string; event_id?: string; event?: EventFields }) =>
    mockEnabled() ? mock.propose(b) : call<Proposal>("/calendar/proposals", { method: "POST", ...body(b) }),
  confirm: (id: string) => (mockEnabled() ? mock.confirm(id) : call<Proposal>(`/calendar/proposals/${encodeURIComponent(id)}/confirm`, { method: "POST" })),
  cancel: (id: string) => (mockEnabled() ? mock.cancel(id) : call<Proposal>(`/calendar/proposals/${encodeURIComponent(id)}/cancel`, { method: "POST" })),
};

// ------------------------------------------------------------------ mock (?mock=1)

const MOCK_CALS: CalendarInfo[] = [
  { key: "me@example.com|primary", id: "primary", account: "me@example.com", summary: "Personal", color: "#7c9cff", foreground: "#000", primary: true, access_role: "owner", writable: true, selected: true, hidden: false },
  { key: "me@school.edu|primary", id: "primary", account: "me@school.edu", summary: "Purdue", color: "#e8b04b", foreground: "#000", primary: true, access_role: "owner", writable: true, selected: true, hidden: false },
  { key: "me@school.edu|classes", id: "classes", account: "me@school.edu", summary: "Classes", color: "#34d399", foreground: "#000", primary: false, access_role: "reader", writable: false, selected: true, hidden: false },
  { key: "me@example.com|pantheon", id: "pantheon", account: "me@example.com", summary: "Pantheon", color: "#f472b6", foreground: "#000", primary: false, access_role: "owner", writable: true, selected: true, hidden: false },
];

function mockSeed(): CalEvent[] {
  const out: CalEvent[] = [];
  const now = new Date();
  const monday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - ((now.getDay() + 6) % 7));
  let n = 0;
  const add = (day: number, h: number, m: number, mins: number, title: string, cal: number, extra: Partial<CalEvent> = {}) => {
    const s = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + day, h, m);
    const e = new Date(s.getTime() + mins * 60000);
    const c = MOCK_CALS[cal];
    out.push({
      id: `m${n++}`, key: `${c.key}|m${n}`, calendar_id: c.id, calendar_key: c.key, calendar: c.summary, account: c.account,
      color: c.color, writable: c.writable, title, start: s.toISOString(), end: e.toISOString(), all_day: false,
      location: null, description: null, html_link: "https://calendar.google.com/", meet_link: null, busy: true,
      response: null, attendees: 0, recurring: false, ...extra,
    });
  };
  for (const d of [0, 2, 4]) add(d, 10, 30, 75, "CS 373 · Lecture", 2, { location: "LWSN B155", recurring: true });
  for (const d of [1, 3]) add(d, 13, 30, 75, "MA 351 · Lecture", 2, { location: "UNIV 101", recurring: true });
  for (const d of [0, 1, 2, 3, 4]) add(d, 9, 0, 15, "Pantheon standup", 3, { meet_link: "https://meet.google.com/abc-defg-hij", attendees: 4 });
  add(0, 15, 0, 120, "Pantheon · lesson synthesis", 3);
  add(1, 17, 0, 60, "Gym", 0);
  add(2, 15, 0, 60, "Office hours (CS 373)", 1, { busy: false });
  add(2, 19, 0, 90, "Dinner w/ Arjun", 0, { location: "Harry's" });
  add(3, 16, 0, 45, "Advisor meeting", 1, { attendees: 2, description: "Bring the course plan for spring." });
  add(4, 14, 0, 180, "Deep work: TanayOS", 0);
  add(5, 11, 0, 120, "Laundry + groceries", 0);
  add(6, 20, 0, 60, "Weekly review", 0);
  const sat = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 5);
  out.push({
    id: "allday", key: "me@school.edu|primary|allday", calendar_id: "primary", calendar_key: MOCK_CALS[1].key, calendar: "Purdue",
    account: "me@school.edu", color: MOCK_CALS[1].color, writable: true, title: "Homecoming", start: sat.toISOString(),
    end: new Date(sat.getTime() + 86400000).toISOString(), all_day: true, location: null, description: null, html_link: null,
    meet_link: null, busy: false, response: null, attendees: 0, recurring: false,
  });
  return out;
}

const delay = <T,>(v: T, ms = 220) => new Promise<T>((r) => setTimeout(() => r(v), ms));

const mock = {
  configured: true,
  accounts: [
    { email: "me@example.com", scopes: [], services: ["calendar", "gmail"], connected_at: new Date(Date.now() - 3 * 86400000).toISOString(), needs_reconnect: false },
    { email: "me@school.edu", scopes: [], services: ["calendar"], connected_at: new Date(Date.now() - 8 * 86400000).toISOString(), needs_reconnect: true, last_error: "refresh token expired or revoked" },
  ] as GoogleAccount[],
  store: null as CalEvent[] | null,
  proposals: new Map<string, Proposal>(),
  settings: { work_start: 9, work_end: 22, default_account: null, default_calendar: "primary", hidden_calendars: [] } as CalSettings,

  all(): CalEvent[] {
    if (!this.store) this.store = mockSeed();
    return this.store;
  },
  status(): Promise<GoogleStatus> {
    return delay({
      client_configured: this.configured,
      client_id_hint: this.configured ? "123456789-…apps.googleusercontent.com" : null,
      redirect_uri: "http://127.0.0.1:4200/api/integrations/google/callback",
      accounts: this.accounts,
    });
  },
  setClient(id: string) {
    if (!id.endsWith(".apps.googleusercontent.com")) return Promise.reject(new Error("That doesn't look like a Google OAuth client ID."));
    this.configured = true;
    return this.status();
  },
  clearClient() {
    this.configured = false;
    return this.status();
  },
  connect() {
    return delay({ url: "about:blank#mock-google-consent", state: "mock" });
  },
  disconnect(email: string) {
    this.accounts = this.accounts.filter((a) => a.email !== email);
    return delay({ disconnected: email, revoked: true });
  },
  calendars() {
    return delay({ calendars: MOCK_CALS.map((c) => ({ ...c, hidden: this.settings.hidden_calendars.includes(c.key) })), errors: [] });
  },
  events(start: string, end: string): Promise<EventsResponse> {
    const lo = Date.parse(start), hi = Date.parse(end);
    const hidden = new Set(this.settings.hidden_calendars);
    const events = this.all()
      .filter((e) => Date.parse(e.start) < hi && Date.parse(e.end) > lo && !hidden.has(e.calendar_key))
      .sort((a, b) => a.start.localeCompare(b.start));
    return delay({ events, calendars: MOCK_CALS.map((c) => ({ ...c, hidden: hidden.has(c.key) })), errors: [], start, end });
  },
  findTime(b: { duration_minutes: number; start: string; end: string; max_slots?: number }) {
    const busy = this.all().filter((e) => e.busy && !e.all_day).map((e) => [Date.parse(e.start), Date.parse(e.end)] as const);
    const slots: Slot[] = [];
    const step = 15 * 60000, need = b.duration_minutes * 60000;
    let t = Math.max(Date.parse(b.start), Math.ceil(Date.now() / step) * step);
    const hi = Date.parse(b.end);
    while (t + need <= hi && slots.length < (b.max_slots ?? 6)) {
      const d = new Date(t);
      const h = d.getHours() + d.getMinutes() / 60;
      const endH = h + b.duration_minutes / 60;
      const clash = busy.some(([s, e]) => s < t + need && e > t);
      if (h >= this.settings.work_start && endH <= this.settings.work_end && !clash) {
        slots.push({ start: d.toISOString(), end: new Date(t + need).toISOString(), label: d.toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" }) });
        t += Math.max(need, 3 * 3600000);
      } else t += step;
    }
    return delay({ slots, work_start: this.settings.work_start, work_end: this.settings.work_end });
  },
  propose(b: { action: Proposal["action"]; event_id?: string; event?: EventFields }): Promise<Proposal> {
    const before = b.event_id ? this.all().find((e) => e.id === b.event_id) ?? null : null;
    const ev = b.event ?? {};
    const fmt = (s?: string, e?: string) =>
      s && e ? `${new Date(s).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" })} ${new Date(s).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}–${new Date(e).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "";
    const preview =
      b.action === "create"
        ? `**Create** “${ev.title}” — ${fmt(ev.start, ev.end)}`
        : b.action === "delete"
          ? `**Delete** “${before?.title}” — ${fmt(before?.start, before?.end)}`
          : `**Update** “${before?.title}” — ${fmt(before?.start, before?.end)} → **${fmt(ev.start ?? before?.start, ev.end ?? before?.end)}**`;
    const p: Proposal = {
      id: `cal_mock${this.proposals.size}`, action: b.action, account: "me@example.com", calendar_id: "primary", event_id: b.event_id ?? null,
      event: ev, before, preview, summary: preview.replace(/\*\*/g, "").replace(/^\w+ /, ""), status: "pending", result: null, error: null,
      created_at: new Date().toISOString(),
    };
    this.proposals.set(p.id, p);
    return delay(p);
  },
  confirm(id: string): Promise<Proposal> {
    const p = this.proposals.get(id);
    if (!p) return Promise.reject(new Error("unknown proposal"));
    const all = this.all();
    if (p.action === "create" && p.event.start && p.event.end) {
      const c = MOCK_CALS[0];
      all.push({
        id: `m${all.length + 100}`, key: `${c.key}|new${all.length}`, calendar_id: "primary", calendar_key: c.key, calendar: c.summary, account: c.account,
        color: c.color, writable: true, title: p.event.title ?? "Busy", start: p.event.start, end: p.event.end, all_day: false, location: null,
        description: null, html_link: null, meet_link: null, busy: true, response: null, attendees: 0, recurring: false,
      });
    } else if (p.action === "delete") {
      this.store = all.filter((e) => e.id !== p.event_id);
    } else if (p.action === "update") {
      const e = all.find((x) => x.id === p.event_id);
      if (e) Object.assign(e, { start: p.event.start ?? e.start, end: p.event.end ?? e.end, title: p.event.title ?? e.title });
    }
    p.status = "done";
    return delay(p);
  },
  cancel(id: string): Promise<Proposal> {
    const p = this.proposals.get(id);
    if (!p) return Promise.reject(new Error("unknown proposal"));
    p.status = "cancelled";
    return delay(p);
  },
};
