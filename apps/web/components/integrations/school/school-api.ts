// School deadlines client for /api/integrations/school/* (Brightspace iCal feed + Gradescope via the extension),
// with an in-memory mock backend for ?mock=1.

import { API_URL, mockEnabled } from "@/lib/config";

export type DeadlineType = "assignment" | "quiz" | "exam" | "discussion" | "other";

export interface SchoolDeadline {
  key: string;
  uid: string;
  uids: string[];
  sources: ("brightspace" | "gradescope")[];
  course: string;
  course_name: string;
  title: string;
  type: DeadlineType;
  due_at: string;
  url: string;
  links: { source: string; url: string }[];
  submitted: boolean;
  status: string;
  done: boolean;
  manual_done: boolean;
  overdue: boolean;
}

export interface SchoolSettings {
  reminders_hours: number[];
  notifications: boolean;
  todoist: boolean;
  skip_types: DeadlineType[];
}

export interface GradescopeCourse {
  id: string;
  code: string;
  name: string;
  term: string;
  synced_at: string | null;
}

export interface SchoolStatus {
  brightspace: {
    configured: boolean;
    url_hint: string | null;
    host_ok: boolean;
    count: number;
    ok?: boolean;
    error?: string | null;
    last_sync?: string | null;
    last_attempt?: string | null;
  };
  gradescope: {
    count: number;
    last_sync?: string | null;
    courses?: GradescopeCourse[];
    skipped_no_due?: number;
  };
  settings: SchoolSettings;
  todoist_available: boolean;
  total: number;
}

export interface DeadlinesResponse {
  now: string;
  tz: string;
  deadlines: SchoolDeadline[];
  courses: string[];
  brightspace: { configured: boolean; last_sync?: string | null; ok?: boolean; error?: string | null };
  gradescope: { last_sync?: string | null };
}

const BASE = "/api/integrations/school";

async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 25_000);
  try {
    const res = await fetch(`${API_URL}${BASE}${path}`, {
      ...init,
      signal: ctrl.signal,
      headers: init.body ? { "Content-Type": "application/json" } : undefined,
    });
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      const d = data && typeof data === "object" && "detail" in data ? (data as { detail: unknown }).detail : null;
      throw new Error(typeof d === "string" ? d : `HTTP ${res.status}`);
    }
    return data as T;
  } finally {
    clearTimeout(timer);
  }
}

// ------------------------------------------------------------------ mock

const H = 3600_000;
const D = 24 * H;

function at(offsetMs: number, hour?: number, minute = 59): string {
  const d = new Date(Date.now() + offsetMs);
  if (hour !== undefined) d.setHours(hour, minute, 0, 0);
  return d.toISOString();
}

function mk(
  key: string,
  course: string,
  title: string,
  type: DeadlineType,
  due_at: string,
  extra: Partial<SchoolDeadline> = {},
): SchoolDeadline {
  const sources = extra.sources || ["brightspace"];
  const submitted = !!extra.submitted;
  const done = submitted || !!extra.manual_done;
  return {
    key,
    uid: key,
    uids: [key],
    sources,
    course,
    course_name: "",
    title,
    type,
    due_at,
    url: "#",
    links: sources.map((s) => ({ source: s, url: "#" })),
    submitted,
    status: submitted ? "Submitted" : "",
    done,
    manual_done: !!extra.manual_done,
    overdue: new Date(due_at).getTime() < Date.now() && !done,
    ...extra,
  };
}

const mockState: { status: SchoolStatus; deadlines: SchoolDeadline[] | null } = {
  status: {
    brightspace: {
      configured: true,
      url_hint: "purdue.brightspace.com/…/feed.ics?•••",
      host_ok: true,
      count: 14,
      ok: true,
      error: null,
      last_sync: new Date(Date.now() - 12 * 60_000).toISOString(),
    },
    gradescope: {
      count: 9,
      last_sync: new Date(Date.now() - 3 * H).toISOString(),
      courses: [
        { id: "812345", code: "CS373", name: "Data Mining and Machine Learning", term: "Fall 2026", synced_at: null },
        { id: "812346", code: "CS471", name: "Introduction to Artificial Intelligence", term: "Fall 2026", synced_at: null },
      ],
    },
    settings: { reminders_hours: [72, 24, 3], notifications: true, todoist: false, skip_types: [] },
    todoist_available: true,
    total: 23,
  },
  deadlines: null,
};

function mockDeadlines(): SchoolDeadline[] {
  if (!mockState.deadlines) {
    mockState.deadlines = [
      mk("m1", "CS373", "Homework 2", "assignment", at(-1 * D, 23), { sources: ["brightspace", "gradescope"] }),
      mk("m2", "CS471", "Quiz 3", "quiz", at(-2 * D, 23), { submitted: true, sources: ["gradescope"] }),
      mk("m3", "CS471", "Quiz 4", "quiz", at(5 * H), { sources: ["brightspace", "gradescope"], submitted: true }),
      mk("m4", "ENGL106", "Weekly discussion post", "discussion", at(0, 23)),
      mk("m5", "CS373", "HW3", "assignment", at(1 * D, 23), { sources: ["brightspace", "gradescope"] }),
      mk("m6", "MA261", "WebWork 7", "assignment", at(1 * D, 9, 0)),
      mk("m7", "CS471", "Project 1: Search", "assignment", at(3 * D, 23), { sources: ["gradescope"] }),
      mk("m8", "CS373", "Midterm Exam 1", "exam", at(4 * D, 20, 0)),
      mk("m9", "STAT350", "Lab 5", "assignment", at(5 * D, 17, 0), { manual_done: true }),
      mk("m10", "CS471", "Written HW 2", "assignment", at(9 * D, 23), { sources: ["gradescope"] }),
      mk("m11", "ENGL106", "Essay 2 draft", "assignment", at(12 * D, 23)),
      mk("m12", "MA261", "Exam 2", "exam", at(16 * D, 20, 0)),
    ].sort((a, b) => a.due_at.localeCompare(b.due_at));
  }
  return mockState.deadlines;
}

const delay = <T,>(v: T) => new Promise<T>((r) => setTimeout(() => r(v), 150));

// ------------------------------------------------------------------ API

export const schoolApi = {
  status(): Promise<SchoolStatus> {
    if (mockEnabled()) return delay(structuredClone(mockState.status));
    return req("/status");
  },
  setIcal(url: string): Promise<SchoolStatus> {
    if (mockEnabled()) {
      if (!/^(https|webcal):\/\//i.test(url.trim())) {
        return Promise.reject(new Error("Paste the https:// calendar feed link from Brightspace (Calendar → Subscribe)."));
      }
      mockState.status.brightspace = {
        ...mockState.status.brightspace,
        configured: true,
        ok: true,
        error: null,
        last_sync: new Date().toISOString(),
        url_hint: "purdue.brightspace.com/…/feed.ics?•••",
      };
      return delay(structuredClone(mockState.status));
    }
    return req("/brightspace", { method: "POST", body: JSON.stringify({ url }) });
  },
  removeIcal(): Promise<SchoolStatus> {
    if (mockEnabled()) {
      mockState.status.brightspace = { configured: false, url_hint: null, host_ok: false, count: 0 };
      return delay(structuredClone(mockState.status));
    }
    return req("/brightspace", { method: "DELETE" });
  },
  syncBrightspace(): Promise<SchoolStatus> {
    if (mockEnabled()) {
      mockState.status.brightspace.last_sync = new Date().toISOString();
      return delay(structuredClone(mockState.status));
    }
    return req("/brightspace/sync", { method: "POST" });
  },
  settings(patch: Partial<SchoolSettings>): Promise<SchoolSettings> {
    if (mockEnabled()) {
      mockState.status.settings = { ...mockState.status.settings, ...patch };
      if (patch.reminders_hours) mockState.status.settings.reminders_hours = [...patch.reminders_hours].sort((a, b) => b - a);
      return delay(structuredClone(mockState.status.settings));
    }
    return req("/settings", { method: "PATCH", body: JSON.stringify(patch) });
  },
  deadlines(days = 60, pastDays = 7): Promise<DeadlinesResponse> {
    if (mockEnabled()) {
      const list = mockDeadlines();
      return delay({
        now: new Date().toISOString(),
        tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
        deadlines: structuredClone(list),
        courses: [...new Set(list.map((d) => d.course))].sort(),
        brightspace: { configured: true, last_sync: mockState.status.brightspace.last_sync, ok: true },
        gradescope: { last_sync: mockState.status.gradescope.last_sync },
      });
    }
    return req(`/deadlines?days=${days}&past_days=${pastDays}`);
  },
  setDone(key: string, done: boolean): Promise<{ ok: boolean }> {
    if (mockEnabled()) {
      const d = mockDeadlines().find((x) => x.key === key);
      if (d) {
        d.manual_done = done;
        d.done = d.submitted || done;
        d.overdue = new Date(d.due_at).getTime() < Date.now() && !d.done;
      }
      return delay({ ok: true });
    }
    return req("/deadlines/done", { method: "POST", body: JSON.stringify({ key, done }) });
  },
};

// ------------------------------------------------------------------ display helpers

const PALETTE = [
  { chip: "bg-sky-500/15 text-sky-300 border-sky-400/25", dot: "bg-sky-400" },
  { chip: "bg-violet-500/15 text-violet-300 border-violet-400/25", dot: "bg-violet-400" },
  { chip: "bg-emerald-500/15 text-emerald-300 border-emerald-400/25", dot: "bg-emerald-400" },
  { chip: "bg-amber-500/15 text-amber-300 border-amber-400/25", dot: "bg-amber-400" },
  { chip: "bg-rose-500/15 text-rose-300 border-rose-400/25", dot: "bg-rose-400" },
  { chip: "bg-cyan-500/15 text-cyan-300 border-cyan-400/25", dot: "bg-cyan-400" },
  { chip: "bg-fuchsia-500/15 text-fuchsia-300 border-fuchsia-400/25", dot: "bg-fuchsia-400" },
  { chip: "bg-lime-500/15 text-lime-300 border-lime-400/25", dot: "bg-lime-400" },
];

/** Stable color per course code (same everywhere in TanayOS). */
export function courseColor(code: string) {
  let h = 0;
  for (const ch of code || "?") h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

/** "CS373" → "CS 373". */
export function displayCourse(code: string): string {
  const m = /^([A-Z]+)(\d+)$/.exec(code || "");
  return m ? `${m[1]} ${m[2]}` : code || "Other";
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export function hoursLabel(h: number): string {
  if (h >= 24 && h % 24 === 0) return `${h / 24} day${h === 24 ? "" : "s"}`;
  return `${h} hour${h === 1 ? "" : "s"}`;
}
