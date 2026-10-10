// Client for /api/integrations/briefing/* (daily briefing + weekly technical summaries). `?mock=1` serves demo data.

import { API_URL, mockEnabled } from "@/lib/config";
import { mockBriefing } from "./mock";

export interface BriefingSection {
  title: string;
  source?: string;
  priority?: number;
  headline?: string;
  count?: number;
}

export interface Briefing {
  title: string;
  markdown: string;
  intro: string;
  headline: string[];
  notification: string;
  sections: BriefingSection[];
  available_sections: string[];
  since: string;
  generated_at: string;
  sent_today?: boolean;
  last_sent_at?: string | null;
}

export interface DailySettings {
  enabled: boolean;
  time: string;
  intro: boolean;
  notify: boolean;
  sections: Record<string, boolean>;
}

export type Writer = "auto" | "claude" | "gemini" | "local" | "facts";

export interface WeeklySettings {
  enabled: boolean;
  weekday: number;
  time: string;
  writer: Writer;
  allow_gemini: boolean;
  claude_model: string;
  skip_claude_above_percent: number;
  notify: boolean;
}

export interface BriefingSettings {
  daily: DailySettings;
  weekly: WeeklySettings;
  state?: Record<string, unknown>;
  timezone?: string;
  own_sections?: Record<string, string>;
  next_weekly_slot?: string;
}

export interface SummaryTotals {
  projects: number;
  commits: number;
  runs: number;
  insertions: number;
  deletions: number;
}

export interface SummaryEntry {
  week: string;
  title: string;
  generated_at?: string;
  provider?: string;
  model?: string;
  cost_usd?: number | null;
  projects?: string[];
  totals?: SummaryTotals;
  attempts?: string[];
  reason?: string;
}

export interface Summary extends SummaryEntry {
  markdown: string;
}

export interface JobStatus {
  running: boolean;
  week?: string;
  stage?: string;
  ok?: boolean;
  error?: string;
  provider?: string;
  model?: string;
  started_at?: string;
  finished_at?: string;
}

export interface WeeklyList {
  summaries: SummaryEntry[];
  status: JobStatus;
  current_week: string;
}

const BASE = "/api/integrations/briefing";

async function call<T>(path: string, init: RequestInit & { timeoutMs?: number } = {}): Promise<T> {
  const { timeoutMs = 20000, ...rest } = init;
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${API_URL}${BASE}${path}`, {
      ...rest,
      signal: ctrl.signal,
      headers: rest.body ? { "Content-Type": "application/json" } : undefined,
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
    clearTimeout(t);
  }
}

const delay = <T,>(v: T, ms = 250) => new Promise<T>((r) => setTimeout(() => r(v), ms));

export const briefingApi = {
  today: (intro = false) =>
    mockEnabled() ? delay(mockBriefing.today()) : call<Briefing>(`/today${intro ? "?intro=1" : ""}`, { timeoutMs: 45000 }),
  sendNow: () =>
    mockEnabled()
      ? delay({ sent: true, notification: mockBriefing.today().notification })
      : call<{ sent: boolean; notification: string }>("/send-now", { method: "POST", timeoutMs: 60000 }),
  settings: () => (mockEnabled() ? delay(mockBriefing.settings()) : call<BriefingSettings>("/settings")),
  saveSettings: (patch: { daily?: Partial<DailySettings>; weekly?: Partial<WeeklySettings> }) =>
    mockEnabled() ? delay(mockBriefing.saveSettings(patch)) : call<BriefingSettings>("/settings", { method: "PUT", body: JSON.stringify(patch) }),
  weekly: () => (mockEnabled() ? delay(mockBriefing.weekly()) : call<WeeklyList>("/weekly")),
  summary: (week: string) =>
    mockEnabled() ? delay(mockBriefing.summary(week)) : call<Summary>(`/weekly/${encodeURIComponent(week)}`),
  status: () => (mockEnabled() ? delay(mockBriefing.status()) : call<JobStatus>("/weekly/status")),
  generate: (week?: string) =>
    mockEnabled()
      ? delay(mockBriefing.generate(week))
      : call<{ started: boolean; status: JobStatus }>("/weekly/generate", { method: "POST", body: JSON.stringify(week ? { week } : {}) }),
};
